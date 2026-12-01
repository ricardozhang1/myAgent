"""会话业务、进程内互斥、事务与失败边界。"""

import asyncio
import logging
import re
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, aclosing, asynccontextmanager
from dataclasses import dataclass
from time import monotonic
from uuid import UUID, uuid4

import anyio
from langchain.agents.middleware.model_call_limit import ModelCallLimitExceededError
from langgraph.errors import GraphRecursionError
from openai import APIError
from psycopg import AsyncConnection
from psycopg import Error as PostgresError
from psycopg_pool import PoolTimeout

from app.agent.runtime import AgentResultError, AgentRuntime
from app.agent.tools.files import FileToolError
from app.models.session import AgentEvent, KnowledgeContext, PublicMessage, Session
from app.repos.session_repo import SessionRepo
from app.services.knowledge_service import KnowledgeError, KnowledgeService

logger = logging.getLogger(__name__)


class SessionError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


def execution_error(error: Exception) -> SessionError:
    if isinstance(error, KnowledgeError):
        return SessionError(error.code, error.message)
    if isinstance(error, SessionError):
        return error
    if isinstance(error, (ModelCallLimitExceededError, GraphRecursionError)):
        return SessionError("budget_exceeded", "本轮调用预算已用完，请创建新会话。")
    if isinstance(error, TimeoutError):
        return SessionError("execution_timeout", "本轮执行超过时限，请创建新会话。")
    if isinstance(error, (PostgresError, PoolTimeout)):
        return SessionError("storage_unavailable", "会话存储不可用。")
    if isinstance(error, FileToolError):
        return SessionError("tool_failed", "文件工具访问被拒绝或超过输出限制。")
    if isinstance(error, (APIError, AgentResultError)):
        return SessionError("upstream_failed", "模型或工具未返回可用结果。")
    logger.error("Session execution failed (%s)", type(error).__name__)
    return SessionError("internal_error", "执行失败，请创建新会话。")


@dataclass
class PreparedTurn:
    session: Session
    id: UUID
    message: str
    deadline: float
    context: KnowledgeContext
    completed: bool = False
    error_code: str = "execution_cancelled"


class SessionService:
    def __init__(
        self,
        connections: Callable[[], AbstractAsyncContextManager[AsyncConnection]] | None,
        repo: SessionRepo,
        agent: AgentRuntime | None,
        *,
        timeout: float = 120,
        knowledge: KnowledgeService | None = None,
    ) -> None:
        self.connections = connections
        self.repo = repo
        self.agent = agent
        self.timeout = timeout
        self.knowledge = knowledge
        self.busy: set[UUID] = set()

    def require_storage(self) -> None:
        if self.connections is None:
            raise SessionError("storage_unavailable", "请配置并初始化 PostgreSQL。")

    async def create(self, knowledge_base_ids: tuple[UUID, ...] = (), *, owner_id: UUID) -> UUID:
        self.require_storage()
        knowledge_base_ids = tuple(dict.fromkeys(knowledge_base_ids))
        await self.knowledge_context(knowledge_base_ids, owner_id=owner_id)
        id = uuid4()
        try:
            async with self.connections() as connection, connection.transaction():
                await self.repo.create(
                    connection, id, str(uuid4()), knowledge_base_ids, owner_id=owner_id
                )
        except (PostgresError, PoolTimeout) as error:
            raise execution_error(error) from None
        return id

    async def knowledge_context(self, ids: tuple[UUID, ...], *, owner_id: UUID) -> KnowledgeContext:
        if not ids:
            return KnowledgeContext(owner_id=owner_id)
        if self.knowledge is None:
            raise SessionError("knowledge_not_configured", "请配置知识服务。")
        try:
            bases = await self.knowledge.validate_scope(ids, owner_id=owner_id)
        except KnowledgeError as error:
            raise execution_error(error) from None
        return KnowledgeContext(ids, bases, owner_id=owner_id)

    def citations(self, answer: str, context: KnowledgeContext) -> list[dict[str, str]]:
        ids = list(dict.fromkeys(re.findall(r"\[([0-9]+)\]", answer)))
        if any(id not in context.evidence for id in ids):
            raise SessionError("invalid_citation", "回答包含本轮未提供的知识引用。")
        return [context.evidence[id] for id in ids]

    async def history(self, id: UUID, *, owner_id: UUID) -> list[PublicMessage]:
        self.require_storage()
        try:
            async with self.connections() as connection:
                session = await self.repo.get(connection, id)
                if session is None or session.owner_id is None or session.owner_id != owner_id:
                    raise SessionError("session_not_found", "会话不存在。")
                return await self.repo.history(connection, id)
        except (PostgresError, PoolTimeout) as error:
            raise execution_error(error) from None

    async def recover(self) -> None:
        self.require_storage()
        async with self.connections() as connection, connection.transaction():
            for id in await self.repo.running_sessions(connection):
                await self.repo.fail(connection, id, "execution_interrupted")
                await self.repo.touch(connection, id, "needs_recovery")

    @asynccontextmanager
    async def prepare(
        self, id: UUID, message: str, *, owner_id: UUID
    ) -> AsyncIterator[PreparedTurn]:
        self.require_storage()
        turn = None
        acquired = False
        try:
            try:
                async with self.connections() as connection, connection.transaction():
                    session = await self.repo.get(connection, id)
                    if session is None or session.owner_id is None or session.owner_id != owner_id:
                        raise SessionError("session_not_found", "会话不存在。")
                    if id in self.busy:
                        raise SessionError("session_busy", "会话正在执行。")
                    self.busy.add(id)
                    acquired = True
                    stats = await self.repo.stats(connection, id)
                    if session.status == "needs_recovery" or stats["running"]:
                        raise SessionError("session_needs_recovery", "会话需要恢复，请创建新会话。")
                    if stats["count"] >= 50:
                        raise SessionError("turn_limit_exceeded", "会话已达到 50 轮上限。")
                    if self.agent is None:
                        raise SessionError(
                            "agent_not_configured", "请配置聊天模型与官方 checkpoint。"
                        )
                    context = await self.knowledge_context(
                        session.knowledge_base_ids, owner_id=owner_id
                    )
                    turn = PreparedTurn(
                        session, uuid4(), message, monotonic() + self.timeout, context
                    )
                    # 预检和 running 提交期间也须容纳断连。
                    with anyio.CancelScope(shield=True):
                        await self.repo.start(connection, turn.id, id, stats["count"] + 1, message)
            except (PostgresError, PoolTimeout) as error:
                raise execution_error(error) from None
            yield turn
        finally:
            try:
                if turn is not None and not turn.completed:
                    # 取消清理有界且不被客户端断连再次打断；失败时保留 running 供恢复识别。
                    with anyio.move_on_after(5, shield=True):
                        try:
                            async with self.connections() as connection, connection.transaction():
                                await self.repo.fail(connection, id, turn.error_code)
                                await self.repo.touch(connection, id, "needs_recovery")
                        except (PostgresError, PoolTimeout) as error:
                            logger.warning("Session cleanup failed (%s)", type(error).__name__)
            finally:
                if acquired:
                    self.busy.discard(id)

    async def execute(self, turn: PreparedTurn) -> AsyncIterator[AgentEvent]:
        assert self.agent is not None
        try:
            async with asyncio.timeout(max(0, turn.deadline - monotonic())):
                context = turn.context
                stream = self.agent.stream(turn.session.thread_id, turn.message, context)
                answer = None
                async with aclosing(stream):
                    async for event in stream:
                        if event.kind == "result":
                            answer = event.data["answer"]
                        else:
                            yield event
                if answer is None:
                    raise AgentResultError("缺少最终结果")
                citations = self.citations(answer, context)
            # checkpoint 已完成；屏蔽断连取消，确定公开事务结果后再释放执行锁。
            with anyio.CancelScope(shield=True):
                async with asyncio.timeout(max(0, turn.deadline - monotonic())):
                    async with self.connections() as connection, connection.transaction():
                        await self.repo.complete(connection, turn.id, answer, citations)
                        await self.repo.touch(connection, turn.session.id, "active")
                    turn.completed = True
            yield AgentEvent("result", {"answer": answer, "citations": citations})
        except Exception as error:
            converted = execution_error(error)
            logger.warning(
                "Session failed (session_id=%s, code=%s)", turn.session.id, converted.code
            )
            turn.error_code = converted.code
            raise converted from None

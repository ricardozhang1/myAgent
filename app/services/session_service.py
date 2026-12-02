"""会话业务、进程内互斥、事务与失败边界。"""

import asyncio
import logging
import re
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, aclosing, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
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
from app.models.approval import (
    Approval,
    FileWrite,
    KnowledgeImport,
    PythonExecution,
    ShellExecution,
)
from app.models.memory import MemoryProposal
from app.models.session import AgentEvent, KnowledgeContext, PublicMessage, Session
from app.repos.approval_repo import ApprovalRepo
from app.repos.session_repo import SessionRepo
from app.services.file_service import FileService, FileWriteError
from app.services.knowledge_service import KnowledgeError, KnowledgeService
from app.services.memory_service import MemoryError, MemoryService
from app.services.python_service import PythonService
from app.services.shell_service import ShellService

logger = logging.getLogger(__name__)


class SessionError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


def execution_error(error: Exception) -> SessionError:
    if isinstance(error, (KnowledgeError, MemoryError)):
        return SessionError(error.code, error.message)
    if isinstance(error, SessionError):
        return error
    if isinstance(error, (ModelCallLimitExceededError, GraphRecursionError)):
        return SessionError("budget_exceeded", "本轮调用预算已用完，请创建新会话。")
    if isinstance(error, TimeoutError):
        return SessionError("execution_timeout", "本轮执行超过时限，请创建新会话。")
    if isinstance(error, (PostgresError, PoolTimeout)):
        return SessionError("storage_unavailable", "会话存储不可用。")
    if isinstance(error, FileWriteError):
        return SessionError("tool_failed", str(error))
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
    message: str | None
    deadline: float
    context: KnowledgeContext
    completed: bool = False
    error_code: str = "execution_cancelled"
    resume: dict | None = None


class SessionService:
    def __init__(
        self,
        connections: Callable[[], AbstractAsyncContextManager[AsyncConnection]] | None,
        repo: SessionRepo,
        agent: AgentRuntime | None,
        *,
        timeout: float = 120,
        knowledge: KnowledgeService | None = None,
        approvals: ApprovalRepo | None = None,
        files: FileService | None = None,
        python: PythonService | None = None,
        shell: ShellService | None = None,
        memory: MemoryService | None = None,
    ) -> None:
        self.connections = connections
        self.repo = repo
        self.agent = agent
        self.timeout = timeout
        self.knowledge = knowledge
        self.approvals = approvals
        self.files = files
        self.python = python
        self.shell = shell
        self.memory = memory
        self.busy: set[UUID] = set()

    def require_storage(self) -> None:
        if self.connections is None:
            raise SessionError("storage_unavailable", "请配置并初始化 PostgreSQL。")

    async def create(self, knowledge_base_ids: tuple[UUID, ...] = (), *, owner_id: UUID) -> UUID:
        self.require_storage()
        knowledge_base_ids = tuple(dict.fromkeys(knowledge_base_ids))
        id = uuid4()
        try:
            async with AsyncExitStack() as stack:
                if knowledge_base_ids and self.knowledge is not None:
                    await stack.enter_async_context(
                        self.knowledge.access(knowledge_base_ids, owner_id=owner_id)
                    )
                await self.knowledge_context(knowledge_base_ids, owner_id=owner_id)
                async with self.connections() as connection, connection.transaction():
                    await self.repo.create(
                        connection, id, str(uuid4()), knowledge_base_ids, owner_id=owner_id
                    )
        except (PostgresError, PoolTimeout, KnowledgeError) as error:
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
                if (
                    session is None
                    or session.status == "deleted"
                    or session.owner_id is None
                    or session.owner_id != owner_id
                ):
                    raise SessionError("session_not_found", "会话不存在。")
                return await self.repo.history(connection, id)
        except (PostgresError, PoolTimeout) as error:
            raise execution_error(error) from None

    async def expire_approval(
        self, connection: AsyncConnection, session: Session, approval: Approval
    ) -> None:
        assert self.approvals is not None
        if await self.approvals.decide(connection, approval.id, "expired", None):
            await self.repo.fail(connection, session.id, "approval_expired")
            await self.repo.touch(connection, session.id, "needs_recovery")

    async def approval(
        self, id: UUID, *, owner_id: UUID, approval_id: UUID | None = None
    ) -> Approval:
        self.require_storage()
        if self.approvals is None:
            raise SessionError("approval_not_configured", "请配置审批存储。")
        try:
            async with self.connections() as connection, connection.transaction():
                session = await self.repo.get(connection, id)
                if (
                    session is None
                    or session.status == "deleted"
                    or session.owner_id is None
                    or session.owner_id != owner_id
                ):
                    raise SessionError("session_not_found", "会话不存在。")
                approval = await self.approvals.get(connection, id, approval_id)
                if approval is None:
                    raise SessionError("approval_not_found", "审批不存在。")
                if approval.status == "pending" and approval.expires_at <= datetime.now(UTC):
                    await self.expire_approval(connection, session, approval)
                    approval = await self.approvals.get(connection, id, approval.id)
                return approval
        except (PostgresError, PoolTimeout) as error:
            raise execution_error(error) from None

    async def pause_for_approval(self, turn: PreparedTurn, interruption: dict) -> Approval:
        if self.approvals is None:
            raise SessionError("approval_not_configured", "请配置审批存储。")
        if turn.resume is not None:
            raise AgentResultError("同一轮不能再次申请写入")
        request = interruption["request"]
        if request.get("name") not in {
            "import_knowledge",
            "write_sandbox_file",
            "run_python",
            "run_shell",
            "remember",
        } or set(request.get("args", {})) != {"proposal"}:
            raise AgentResultError("知识入库审批格式无效")
        try:
            if request["name"] == "remember":
                if self.memory is None:
                    raise AgentResultError("记忆未配置")
                self.memory.require_storage(turn.session.owner_id)
                MemoryProposal.model_validate(request["args"]["proposal"])
            elif request["name"] == "run_python":
                if self.python is None:
                    raise AgentResultError("隔离 Python 未配置")
                self.python.validate(PythonExecution.model_validate(request["args"]["proposal"]))
            elif request["name"] == "run_shell":
                if self.shell is None:
                    raise AgentResultError("隔离 Shell 未配置")
                self.shell.validate(ShellExecution.model_validate(request["args"]["proposal"]))
            elif request["name"] == "write_sandbox_file":
                if self.files is None:
                    raise AgentResultError("文件写入未配置")
                self.files.validate(FileWrite.model_validate(request["args"]["proposal"]))
            else:
                proposal = KnowledgeImport.model_validate(request["args"]["proposal"])
                self.knowledge.check_scope(
                    proposal.knowledge_base_id, turn.context.knowledge_base_ids
                )
                await self.knowledge.validate_scope(
                    (proposal.knowledge_base_id,), owner_id=turn.session.owner_id
                )
        except ValueError:
            raise AgentResultError("写入提案参数无效") from None
        approval = Approval(
            uuid4(),
            turn.id,
            interruption["interrupt_id"],
            request["tool_call_id"],
            {"name": request["name"], "args": request["args"]},
            {
                "evidence": turn.context.evidence,
                "model_calls": turn.context.model_calls,
                "remaining_seconds": max(0, turn.deadline - monotonic()),
            },
            uuid4(),
            "pending",
            datetime.now(UTC) + timedelta(minutes=15),
        )
        # 官方 astream 已结束，checkpoint 写入成功后才提交公开暂停状态。
        with anyio.CancelScope(shield=True):
            async with self.connections() as connection, connection.transaction():
                await self.approvals.create(connection, approval)
                await self.repo.turn_status(connection, turn.id, "awaiting_approval")
                await self.repo.touch(connection, turn.session.id, "awaiting_approval")
            turn.completed = True  # 已持久化暂停状态，无需按请求断连标为失败。
        return approval

    async def recover(self) -> None:
        self.require_storage()
        async with self.connections() as connection, connection.transaction():
            for id in await self.repo.running_sessions(connection):
                await self.repo.fail(connection, id, "execution_interrupted")
                await self.repo.touch(connection, id, "needs_recovery")

    @asynccontextmanager
    async def prepare(
        self,
        id: UUID,
        message: str | None,
        *,
        owner_id: UUID,
        resume: tuple[UUID, str] | None = None,
    ) -> AsyncIterator[PreparedTurn]:
        self.require_storage()
        turn = None
        acquired = False
        try:
            try:
                async with self.connections() as connection, connection.transaction():
                    session = await self.repo.get(connection, id)
                    if (
                        session is None
                        or session.status == "deleted"
                        or session.owner_id is None
                        or session.owner_id != owner_id
                    ):
                        raise SessionError("session_not_found", "会话不存在。")
                    if id in self.busy:
                        raise SessionError("session_busy", "会话正在执行。")
                    self.busy.add(id)
                    acquired = True
                    session = await self.repo.get(connection, id)
                    if session.status == "deleted":
                        raise SessionError("session_not_found", "会话不存在。")
                    if session.status == "needs_recovery" and resume is None:
                        raise SessionError("session_needs_recovery", "会话需要恢复，请创建新会话。")
                    if self.agent is None:
                        raise SessionError(
                            "agent_not_configured", "请配置聊天模型与官方 checkpoint。"
                        )
                    if resume is None:
                        if session.status == "awaiting_approval":
                            raise SessionError("approval_pending", "请先处理本轮写入审批。")
                        stats = await self.repo.stats(connection, id)
                        if stats["running"]:
                            raise SessionError(
                                "session_needs_recovery", "会话需要恢复，请创建新会话。"
                            )
                        if stats["count"] >= 50:
                            raise SessionError("turn_limit_exceeded", "会话已达到 50 轮上限。")
                        context = await self.knowledge_context(
                            session.knowledge_base_ids, owner_id=owner_id
                        )
                        turn = PreparedTurn(
                            session, uuid4(), message, monotonic() + self.timeout, context
                        )
                        with anyio.CancelScope(shield=True):
                            await self.repo.start(
                                connection, turn.id, id, stats["count"] + 1, message
                            )
                    else:
                        if self.approvals is None:
                            raise SessionError("approval_not_configured", "请配置审批存储。")
                        approval = await self.approvals.get(connection, id, resume[0])
                        if approval is None:
                            raise SessionError("approval_not_found", "审批不存在。")
                        if approval.status != "pending":
                            code = (
                                "approval_expired"
                                if approval.status == "expired"
                                else "approval_consumed"
                            )
                            raise SessionError(code, "审批已过期或已处理，不能重复执行。")
                        if approval.expires_at <= datetime.now(UTC):
                            await self.expire_approval(connection, session, approval)
                        else:
                            if session.status != "awaiting_approval":
                                raise SessionError("approval_consumed", "会话没有可恢复的审批。")
                            context = await self.knowledge_context(
                                session.knowledge_base_ids, owner_id=owner_id
                            )
                            expected = {
                                "interrupt_id": approval.interrupt_id,
                                "request": {
                                    "type": "tool_approval",
                                    "name": approval.action["name"],
                                    "args": approval.action["args"],
                                    "tool_call_id": approval.tool_call_id,
                                },
                            }
                            pending = await self.agent.pending(session.thread_id)
                            if (
                                len(pending) != 1
                                or pending[0]["interrupt_id"] != expected["interrupt_id"]
                                or any(
                                    pending[0]["request"].get(key) != value
                                    for key, value in expected["request"].items()
                                )
                            ):
                                raise SessionError(
                                    "approval_checkpoint_mismatch", "审批与持久化中断不匹配。"
                                )
                            saved = approval.execution_context
                            context.evidence = saved["evidence"]
                            context.model_calls = saved["model_calls"]
                            context.write_requested = True
                            decision = resume[1]
                            if decision not in {"approve", "reject"}:
                                raise SessionError("approval_consumed", "审批决定无效。")
                            if (
                                decision == "approve"
                                and approval.action["name"] == "write_sandbox_file"
                            ):
                                if self.files is None:
                                    raise AgentResultError("文件写入未配置")
                                proposal = FileWrite.model_validate(
                                    approval.action["args"]["proposal"]
                                )
                                self.files.validate(proposal)
                                context.approved_file_write = {
                                    "tool_call_id": approval.tool_call_id,
                                    "proposal": proposal.model_dump(mode="json"),
                                }
                            elif decision == "approve" and approval.action["name"] == "run_python":
                                if self.python is None:
                                    raise AgentResultError("隔离 Python 未配置")
                                proposal = PythonExecution.model_validate(
                                    approval.action["args"]["proposal"]
                                )
                                self.python.validate(proposal)
                                context.approved_python = {
                                    "tool_call_id": approval.tool_call_id,
                                    "proposal": proposal.model_dump(mode="json"),
                                }
                            elif decision == "approve" and approval.action["name"] == "run_shell":
                                if self.shell is None:
                                    raise AgentResultError("隔离 Shell 未配置")
                                proposal = ShellExecution.model_validate(
                                    approval.action["args"]["proposal"]
                                )
                                self.shell.validate(proposal)
                                context.approved_shell = {
                                    "tool_call_id": approval.tool_call_id,
                                    "proposal": proposal.model_dump(mode="json"),
                                }
                            elif decision == "approve" and approval.action["name"] == "remember":
                                if self.memory is None:
                                    raise AgentResultError("记忆未配置")
                                self.memory.require_storage(owner_id)
                                context.approved_memory = {
                                    "tool_call_id": approval.tool_call_id,
                                    "memory_id": str(approval.document_id),
                                    "proposal": MemoryProposal.model_validate(
                                        approval.action["args"]["proposal"]
                                    ).model_dump(mode="json"),
                                }
                            elif decision == "approve":
                                context.approved_import = {
                                    "tool_call_id": approval.tool_call_id,
                                    "document_id": str(approval.document_id),
                                    "proposal": KnowledgeImport.model_validate(
                                        approval.action["args"]["proposal"]
                                    ).model_dump(mode="json"),
                                }
                            turn = PreparedTurn(
                                session,
                                approval.turn_id,
                                None,
                                monotonic() + saved["remaining_seconds"],
                                context,
                                resume={approval.interrupt_id: {"type": decision}},
                            )
                            with anyio.CancelScope(shield=True):
                                if not await self.approvals.decide(
                                    connection,
                                    approval.id,
                                    "approved" if decision == "approve" else "rejected",
                                    owner_id,
                                ):
                                    turn = None
                                    raise SessionError("approval_consumed", "审批已处理。")
                                await self.repo.turn_status(connection, turn.id, "running")
                                await self.repo.touch(connection, id, "active")
            except (PostgresError, PoolTimeout) as error:
                raise execution_error(error) from None
            if turn is None:
                raise SessionError("approval_expired", "审批已过期，请创建新会话。")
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
                stream = self.agent.stream(
                    turn.session.thread_id, turn.message, context, resume=turn.resume
                )
                answer = None
                interruption = None
                async with aclosing(stream):
                    async for event in stream:
                        if event.kind == "interrupt":
                            interruption = event.data
                        elif event.kind == "result":
                            answer = event.data["answer"]
                        else:
                            yield event
                if interruption is not None:
                    approval = await self.pause_for_approval(turn, interruption)
                    yield AgentEvent(
                        "interrupt",
                        {
                            "approval_id": str(approval.id),
                            "expires_at": approval.expires_at.isoformat(),
                        },
                    )
                    return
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

    async def list_owned(
        self, query: str, limit: int, offset: int, *, owner_id: UUID
    ) -> list[Session]:
        self.require_storage()
        try:
            async with self.connections() as conn:
                return await self.repo.list_owned(conn, owner_id, query, limit, offset)
        except (PostgresError, PoolTimeout) as error:
            raise execution_error(error) from None

    async def manage(self, id: UUID, *, owner_id: UUID, name: str | None = None) -> None:
        self.require_storage()
        acquired = False
        try:
            async with self.connections() as conn, conn.transaction():
                session = await self.repo.get(conn, id)
                if session is None or session.owner_id != owner_id:
                    raise SessionError("session_not_found", "会话不存在。")
                if session.status == "deleted":
                    if name is None:
                        return
                    raise SessionError("session_not_found", "会话不存在。")
                if id in self.busy:
                    raise SessionError("session_busy", "会话正在执行。")
                self.busy.add(id)
                acquired = True
                session = await self.repo.get(conn, id)
                if session.status == "deleted":
                    if name is None:
                        return
                    raise SessionError("session_not_found", "会话不存在。")
                if session.status == "awaiting_approval":
                    raise SessionError("approval_pending", "请先处理本轮审批。")
                if (await self.repo.stats(conn, id))["running"]:
                    raise SessionError("session_busy", "会话有未完成执行。")
                if name is None:
                    await self.repo.touch(conn, id, "deleted")
                else:
                    await self.repo.rename(conn, id, name)
        except (PostgresError, PoolTimeout) as error:
            raise execution_error(error) from None
        finally:
            if acquired:
                self.busy.discard(id)

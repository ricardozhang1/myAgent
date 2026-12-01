"""M6.2：官方 HITL 驱动审批暂停、恢复和知识写入。"""

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from auth_helpers import TEST_OWNER
from httpx import ASGITransport, AsyncClient
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessageChunk, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGenerationChunk
from langgraph.checkpoint.memory import InMemorySaver
from test_auth import ALICE, A, B, auth_app
from test_rag import KnowledgeStub
from test_sessions import MemoryRepo, make_app

from app.agent.factory import build_agent
from app.agent.runtime import AgentRuntime
from app.agent.tools.knowledge_write import create_knowledge_write_tool
from app.models.knowledge import Document
from app.services.knowledge_service import KnowledgeError
from app.services.session_service import SessionService


class ApprovalMemoryRepo:
    def __init__(self, repo):
        self.repo = repo
        self.items = {}

    async def create(self, conn, approval):
        assert all(a.turn_id != approval.turn_id for a in self.items.values())
        self.items[approval.id] = approval

    async def get(self, conn, session_id, id=None):
        rows = [
            a for a in self.items.values() if self.repo.turns[a.turn_id]["session_id"] == session_id
        ]
        return next((a for a in reversed(rows) if id is None or a.id == id), None)

    async def decide(self, conn, id, status, owner_id):
        row = self.items[id]
        if row.status != "pending":
            return False
        self.items[id] = replace(row, status=status, decided_by=owner_id)
        return True


class ImportKnowledge(KnowledgeStub):
    def __init__(self):
        super().__init__()
        self.imports = []
        self.failure = False
        self.gate = None
        self.started = asyncio.Event()
        self.cancelled = asyncio.Event()

    async def import_approved(self, kb, title, content, source, *, owner_id, scope, document_id):
        self.check_scope(kb, scope)
        self.started.set()
        try:
            if self.gate is not None:
                await self.gate.wait()
            if self.failure:
                raise KnowledgeError("storage_unavailable", "测试写入失败。")
            self.imports.append((kb, title, content, source, owner_id, document_id))
            return Document(document_id, kb, title, source, content, "ready")
        finally:
            self.cancelled.set()

    def check_scope(self, kb, scope):
        if kb not in scope:
            raise KnowledgeError("knowledge_base_not_found", "知识库不在范围内。")


class ImportModel(BaseChatModel):
    target: str
    calls: int = 0
    again: bool = False
    invalid: bool = False
    multiple_calls: bool = False

    @property
    def _llm_type(self):
        return "scripted-import"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, **kwargs):
        raise NotImplementedError

    async def _astream(self, messages, **kwargs):
        self.calls += 1
        human = max(i for i, m in enumerate(messages) if isinstance(m, HumanMessage))
        results = [m for m in messages[human + 1 :] if isinstance(m, ToolMessage)]
        if results and not self.again:
            text = "已拒绝，未入库。" if results[-1].status == "error" else "知识已入库。"
            yield ChatGenerationChunk(message=AIMessageChunk(content=text))
            return
        proposal = {
            "knowledge_base_id": self.target,
            "title": "部署说明",
            "content": "SECRET_PROPOSED_CONTENT：服务 HTTP 接入。",
            "source": "用户资料",
        }
        if self.invalid:
            proposal["content"] = " "
        calls = [
            {
                "id": str(uuid4()),
                "name": "import_knowledge",
                "index": 0,
                "args": json.dumps({"proposal": proposal}),
            }
        ]
        if self.multiple_calls:
            calls.append({**calls[0], "id": str(uuid4()), "index": 1})
        yield ChatGenerationChunk(
            message=AIMessageChunk(content="正在准备入库申请", tool_call_chunks=calls)
        )


def import_service(
    knowledge=None,
    *,
    repo=None,
    connections=None,
    saver=None,
    approvals=None,
    model=None,
    limit=20,
    extra_tools=(),
):
    knowledge = knowledge or ImportKnowledge()
    model = model or ImportModel(target=str(knowledge.kb))
    repo = repo or MemoryRepo()
    saver = saver or InMemorySaver()
    approvals = approvals or ApprovalMemoryRepo(repo)
    tools = [create_knowledge_write_tool(knowledge.import_approved), *extra_tools]
    graph = build_agent(model, tools, saver, model_limit=limit)
    return (
        SessionService(
            connections or repo.connection,
            repo,
            AgentRuntime(graph, {t.name for t in tools}),
            knowledge=knowledge,
            approvals=approvals,
        ),
        model,
        saver,
    )


async def propose(client, service, knowledge, headers=None):
    id = UUID(
        (
            await client.post(
                "/api/v1/sessions",
                json={"knowledge_base_ids": [str(knowledge.kb)]},
                headers=headers,
            )
        ).json()["session_id"]
    )
    url = f"/api/v1/sessions/{id}"
    response = await client.post(url + "/messages", json={"message": "请入库"}, headers=headers)
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "awaiting_approval"
    approval = response.json()["approval_id"]
    assert "SECRET_PROPOSED_CONTENT" not in response.text
    return id, url, approval


@pytest.mark.parametrize("decision", ["approve", "reject"])
async def test_json_approval_snapshot_resume_and_repeat(decision):
    knowledge = ImportKnowledge()
    service, model, _ = import_service(knowledge)
    async with AsyncClient(
        transport=ASGITransport(app=make_app(service)), base_url="http://test"
    ) as client:
        id, url, approval = await propose(client, service, knowledge)
        assert not knowledge.imports and not service.busy
        assert await service.history(id, owner_id=TEST_OWNER) == []
        assert (await client.post(url + "/messages", json={"message": "other"})).status_code == 409
        review = await client.get(url + f"/approvals/{approval}")
        assert review.status_code == 200
        assert review.json()["action"]["args"]["proposal"]["title"] == "部署说明"
        assert "SECRET_PROPOSED_CONTENT" in review.text
        assert (
            await client.post(url + f"/approvals/{approval}/resume", json={"decision": "edit"})
        ).status_code == 422
        result = await client.post(
            url + f"/approvals/{approval}/resume", json={"decision": decision}
        )
        assert result.status_code == 200, result.text
        assert result.json()["answer"] == (
            "知识已入库。" if decision == "approve" else "已拒绝，未入库。"
        )
        assert len(knowledge.imports) == (decision == "approve")
        assert model.calls == 2
        assert len(await service.history(id, owner_id=TEST_OWNER)) == 2
        assert len(service.repo.turns) == 1
        assert (
            await client.post(url + f"/approvals/{approval}/resume", json={"decision": decision})
        ).status_code == 409
        assert (await client.get(url + "/approval")).json()["status"] == (
            "approved" if decision == "approve" else "rejected"
        )
        assert not service.busy


@pytest.mark.parametrize("mode", ["invalid", "batch", "scope"])
async def test_proposal_validation_and_scope_before_approval(mode):
    knowledge = ImportKnowledge()
    model = ImportModel(
        target=str(uuid4()) if mode == "scope" else str(knowledge.kb),
        invalid=mode == "invalid",
        multiple_calls=mode == "batch",
    )
    service, _, _ = import_service(knowledge, model=model)
    id = await service.create((knowledge.kb,), owner_id=TEST_OWNER)
    async with AsyncClient(
        transport=ASGITransport(app=make_app(service)), base_url="http://test"
    ) as client:
        response = await client.post(f"/api/v1/sessions/{id}/messages", json={"message": "入库"})
    assert response.status_code == (404 if mode == "scope" else 502), response.text
    assert not knowledge.imports and not service.approvals.items
    assert not service.busy


async def test_approval_expiry_is_durable_and_no_write():
    knowledge = ImportKnowledge()
    service, _, _ = import_service(knowledge)
    async with AsyncClient(
        transport=ASGITransport(app=make_app(service)), base_url="http://test"
    ) as client:
        id, url, approval = await propose(client, service, knowledge)
        row = service.approvals.items[UUID(approval)]
        service.approvals.items[row.id] = replace(
            row, expires_at=datetime.now(UTC) - timedelta(seconds=1)
        )
        result = await client.post(
            url + f"/approvals/{approval}/resume", json={"decision": "approve"}
        )
        assert result.status_code == 410, result.text
        assert (await client.get(url + "/approval")).json()["status"] == "expired"
        assert not knowledge.imports
        assert service.repo.sessions[id].status == "needs_recovery"
        assert list(service.repo.turns.values())[0]["status"] == "failed"
        assert not service.busy


async def test_approval_owner_and_checkpoint_binding():
    knowledge = ImportKnowledge()
    service, _, saver = import_service(knowledge)
    async with AsyncClient(
        transport=ASGITransport(app=auth_app(service)), base_url="http://test"
    ) as client:
        id, url, approval = await propose(client, service, knowledge, A)
        for suffix in ["/approval", f"/approvals/{approval}"]:
            assert (await client.get(url + suffix, headers=B)).status_code == 404
        assert (
            await client.post(
                url + f"/approvals/{approval}/resume", json={"decision": "approve"}, headers=B
            )
        ).status_code == 404
        # 与另一个 thread 的中断不可交换。
        row = service.approvals.items[UUID(approval)]
        service.approvals.items[row.id] = replace(row, interrupt_id="forged")
        result = await client.post(
            url + f"/approvals/{approval}/resume", json={"decision": "approve"}, headers=A
        )
        assert result.status_code == 409
        assert result.json()["detail"]["code"] == "approval_checkpoint_mismatch"
        assert not knowledge.imports and service.approvals.items[row.id].status == "pending"
        service.approvals.items[row.id] = row
        rebuilt, _, _ = import_service(
            knowledge, repo=service.repo, saver=saver, approvals=service.approvals
        )
        await rebuilt.recover()
        assert rebuilt.repo.sessions[id].status == "awaiting_approval"
        app = auth_app(rebuilt)
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as new_client:
            response = await new_client.post(
                url + f"/approvals/{approval}/resume", json={"decision": "approve"}, headers=A
            )
            assert response.status_code == 200, response.text
        assert len(knowledge.imports) == 1 and knowledge.imports[0][4] == ALICE


@pytest.mark.parametrize("decision", ["approve", "reject"])
async def test_live_approval_sse_privacy_and_resume(decision):
    from test_sessions import live_client, parse_events

    knowledge = ImportKnowledge()
    service, _, _ = import_service(knowledge)
    id = await service.create((knowledge.kb,), owner_id=TEST_OWNER)
    url = f"/api/v1/sessions/{id}"
    async with live_client(make_app(service)) as client:
        result = await client.post(url + "/messages/stream", json={"message": "请入库"})
        events = parse_events(result.text)
        assert events[-1][0] == "interrupt"
        assert sum(kind in {"interrupt", "done", "error"} for kind, _ in events) == 1
        assert "SECRET_PROPOSED_CONTENT" not in result.text
        assert not knowledge.imports
        approval = events[-1][1]["approval_id"]
        result = await client.post(
            url + f"/approvals/{approval}/resume/stream", json={"decision": decision}
        )
        events = parse_events(result.text)
        assert events[-1][0] == "done"
        assert sum(kind in {"interrupt", "done", "error"} for kind, _ in events) == 1
        assert "SECRET_PROPOSED_CONTENT" not in result.text
        progress = [event["status"] for kind, event in events if kind == "tool"]
        assert progress == (["started", "completed"] if decision == "approve" else [])
        assert len(knowledge.imports) == (decision == "approve")


async def test_decision_concurrency_and_failure_are_not_replayed():
    knowledge = ImportKnowledge()
    service, _, _ = import_service(knowledge)
    knowledge.gate = asyncio.Event()
    async with AsyncClient(
        transport=ASGITransport(app=make_app(service)), base_url="http://test"
    ) as client:
        id, url, approval = await propose(client, service, knowledge)
        path = url + f"/approvals/{approval}/resume"
        first = asyncio.create_task(client.post(path, json={"decision": "approve"}))
        await asyncio.wait_for(knowledge.started.wait(), 3)
        other = await client.post(path, json={"decision": "approve"})
        assert other.status_code == 409
        knowledge.gate.set()
        assert (await first).status_code == 200
        assert len(knowledge.imports) == 1
        assert (await client.post(path, json={"decision": "reject"})).status_code == 409
        # 新轮写入失败也不能重新批准或自动创建另一份文档。
        knowledge.failure = True
        knowledge.gate = None
        await client.post(url + "/messages", json={"message": "再次入库"})
        pending = (await client.get(url + "/approval")).json()["approval_id"]
        failed = await client.post(
            url + f"/approvals/{pending}/resume", json={"decision": "approve"}
        )
        assert failed.status_code == 503, failed.text
        assert (
            await client.post(url + f"/approvals/{pending}/resume", json={"decision": "approve"})
        ).status_code == 409
        assert (
            len(knowledge.imports) == 1 and len(await service.history(id, owner_id=TEST_OWNER)) == 2
        )


@pytest.mark.parametrize("boundary", ["calls", "timeout", "second_write"])
async def test_logical_turn_budget_and_one_write(boundary):
    knowledge = ImportKnowledge()
    model = ImportModel(target=str(knowledge.kb), again=boundary == "second_write")
    service, _, _ = import_service(knowledge, model=model, limit=1 if boundary == "calls" else 20)
    async with AsyncClient(
        transport=ASGITransport(app=make_app(service)), base_url="http://test"
    ) as client:
        id, url, approval = await propose(client, service, knowledge)
        if boundary == "timeout":
            row = service.approvals.items[UUID(approval)]
            service.approvals.items[row.id] = replace(
                row, execution_context={**row.execution_context, "remaining_seconds": 0.02}
            )
            knowledge.gate = asyncio.Event()
        response = await client.post(
            url + f"/approvals/{approval}/resume", json={"decision": "approve"}
        )
        assert (
            response.status_code == {"calls": 429, "timeout": 504, "second_write": 502}[boundary]
        ), response.text
        assert len(knowledge.imports) == (0 if boundary == "timeout" else 1)
        assert len(service.approvals.items) == 1
        assert not service.busy and await service.history(id, owner_id=TEST_OWNER) == []
        if boundary == "timeout":
            await asyncio.wait_for(knowledge.cancelled.wait(), 3)


async def test_paused_response_delivery_failure_preserves_approval():
    knowledge = ImportKnowledge()
    service, _, _ = import_service(knowledge)
    id = await service.create((knowledge.kb,), owner_id=TEST_OWNER)
    app = make_app(service)
    body = json.dumps({"message": "入库"}).encode()
    supplied = False

    async def receive():
        nonlocal supplied
        if not supplied:
            supplied = True
            return {"type": "http.request", "body": body, "more_body": False}
        await asyncio.Event().wait()

    async def send(message):
        if message["type"] == "http.response.body" and b"event: interrupt\n" in message["body"]:
            raise OSError("response lost after approval commit")

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": f"/api/v1/sessions/{id}/messages/stream",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json")],
        "client": ("127.0.0.1", 1),
        "server": ("test", 80),
        "root_path": "",
    }
    from starlette.requests import ClientDisconnect

    with pytest.RaisesGroup(ClientDisconnect):
        await app(scope, receive, send)
    assert service.repo.sessions[id].status == "awaiting_approval"
    assert not service.busy and not knowledge.imports
    assert (await service.approval(id, owner_id=TEST_OWNER)).status == "pending"


@pytest.mark.integration
@pytest.mark.parametrize("mode", ["approve", "reject", "commit_failure", "expire"])
async def test_real_application_pending_rebuild_and_import(mode, monkeypatch):
    import os

    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from test_auth import TOKENS
    from test_knowledge_storage import DeterministicEmbeddings
    from test_knowledge_storage import knowledge as real_knowledge
    from test_session_postgres import cleanup

    from app.core.config import Settings
    from app.main import create_app
    from app.repos.session_repo import SessionRepo

    class FailingCommitRepo(SessionRepo):
        async def complete(self, conn, id, answer, citations):
            await conn.execute("SELECT 1 / 0")

    async with real_knowledge() as (_, pool, _, kb_ids):
        models = []
        kb = None
        id = None

        def make_model(_):
            model = ImportModel(target=str(kb) if kb else "")
            models.append(model)
            return model

        monkeypatch.setattr("app.core.dependencies.create_chat_model", make_model)
        monkeypatch.setattr(
            "app.core.dependencies.create_embeddings", lambda _: DeterministicEmbeddings()
        )
        settings = Settings(
            _env_file=None,
            database_url=os.environ["MYAGENT_TEST_DATABASE_URL"],
            milvus_uri=os.environ["MYAGENT_TEST_MILVUS_URI"],
            auth_tokens=TOKENS,
            llm_base_url="http://localhost:1/v1",
            llm_api_key="test",
            llm_model="scripted",
            embedding_base_url="http://localhost:1/v1",
            embedding_api_key="test",
            embedding_model="deterministic",
            embedding_dimension=2,
        )
        try:
            app = create_app(settings)
            async with (
                app.router.lifespan_context(app),
                AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
            ):
                result = await client.post(
                    "/api/v1/knowledge-bases", json={"name": "approval"}, headers=A
                )
                kb = UUID(result.json()["knowledge_base_id"])
                kb_ids.append(kb)
                models[-1].target = str(kb)
                result = await client.post(
                    "/api/v1/sessions", json={"knowledge_base_ids": [str(kb)]}, headers=A
                )
                id = UUID(result.json()["session_id"])
                url = f"/api/v1/sessions/{id}"
                result = await client.post(url + "/messages", json={"message": "请入库"}, headers=A)
                assert result.status_code == 202, result.text
                approval = result.json()["approval_id"]
                review = (await client.get(url + f"/approvals/{approval}", headers=A)).json()
                async with pool.connection() as conn:
                    assert (
                        await (
                            await conn.execute(
                                "SELECT count(*) AS n FROM documents WHERE knowledge_base_id=%s",
                                (kb,),
                            )
                        ).fetchone()
                    )["n"] == 0
                    if mode == "expire":
                        await conn.execute(
                            "UPDATE knowledge_approvals SET "
                            "created_at=now()-interval '20 minutes', "
                            "expires_at=now()-interval '1 second' WHERE id=%s",
                            (UUID(approval),),
                        )
            if mode == "commit_failure":
                monkeypatch.setattr("app.core.dependencies.SessionRepo", FailingCommitRepo)
            # 真实创建新连接池、图与官方 saver，恢复已持久化的暂停任务。
            rebuilt = create_app(settings)
            async with (
                rebuilt.router.lifespan_context(rebuilt),
                AsyncClient(transport=ASGITransport(app=rebuilt), base_url="http://test") as client,
            ):
                current = (await client.get(url + "/approval", headers=A)).json()
                assert current["approval_id"] == approval
                assert current["action"] == review["action"]
                path = url + f"/approvals/{approval}/resume"
                assert (
                    await client.post(path, json={"decision": "approve"}, headers=B)
                ).status_code == 404
                result = await client.post(
                    path, json={"decision": "reject" if mode == "reject" else "approve"}, headers=A
                )
                expected = {"approve": 200, "reject": 200, "commit_failure": 503, "expire": 410}[
                    mode
                ]
                assert result.status_code == expected, result.text
                repeated = await client.post(path, json={"decision": "approve"}, headers=A)
                assert repeated.status_code == (410 if mode == "expire" else 409)
                history = (await client.get(url + "/messages", headers=A)).json()["messages"]
                assert len(history) == (2 if mode in {"approve", "reject"} else 0)
                async with pool.connection() as conn:
                    row = await (
                        await conn.execute(
                            "SELECT status,decided_by FROM knowledge_approvals WHERE id=%s",
                            (UUID(approval),),
                        )
                    ).fetchone()
                    assert (
                        row["status"]
                        == {
                            "approve": "approved",
                            "reject": "rejected",
                            "commit_failure": "approved",
                            "expire": "expired",
                        }[mode]
                    )
                    assert row["decided_by"] == (None if mode == "expire" else ALICE)
                    count = (
                        await (
                            await conn.execute(
                                "SELECT count(*) AS n FROM documents WHERE knowledge_base_id=%s",
                                (kb,),
                            )
                        ).fetchone()
                    )["n"]
                    assert count == (mode in {"approve", "commit_failure"})
                if count:
                    document_id = UUID(review["document_id"])
                    knowledge = rebuilt.state.knowledge_service
                    doc = await knowledge.get(kb, document_id, owner_id=ALICE)
                    assert doc.status == "ready" and "SECRET_PROPOSED_CONTENT" in doc.content
                    rows = await knowledge.search(kb, "服务", 5, owner_id=ALICE)
                    assert rows and rows[0].document_id == document_id
                    # 稳定审批 document_id 重放只返回同一 ready 文档，不重复分块/向量。
                    proposal = review["action"]["args"]["proposal"]
                    assert (
                        await knowledge.import_approved(
                            kb,
                            proposal["title"],
                            proposal["content"],
                            proposal["source"],
                            owner_id=ALICE,
                            scope=(kb,),
                            document_id=document_id,
                        )
                    ).id == document_id
        finally:
            if id is not None:
                await cleanup(pool, AsyncPostgresSaver(pool), [id])


async def test_live_resume_disconnect_cancels_write_and_releases_lock():
    from test_sessions import live_client

    knowledge = ImportKnowledge()
    knowledge.gate = asyncio.Event()
    service, _, _ = import_service(knowledge)
    async with live_client(make_app(service)) as client:
        id, url, approval = await propose(client, service, knowledge)
        path = url + f"/approvals/{approval}/resume/stream"
        async with client.stream("POST", path, json={"decision": "approve"}) as response:
            assert response.status_code == 200
            await asyncio.wait_for(knowledge.started.wait(), 3)
        await asyncio.wait_for(knowledge.cancelled.wait(), 3)
        for _ in range(100):
            if not service.busy:
                break
            await asyncio.sleep(0.01)
        assert not service.busy and not knowledge.imports
        assert service.repo.sessions[id].status == "needs_recovery"
        assert (await client.post(path, json={"decision": "approve"})).status_code == 409


@pytest.mark.integration
async def test_real_pause_transaction_failure_is_not_reported_as_pending():
    from test_session_postgres import cleanup, database

    from app.repos.approval_repo import ApprovalRepo
    from app.repos.session_repo import SessionRepo

    class FailingApprovalRepo(ApprovalRepo):
        async def create(self, conn, approval):
            await super().create(conn, approval)
            await conn.execute("SELECT 1 / 0")

    knowledge = ImportKnowledge()
    async with database() as (pool, saver):
        service, _, _ = import_service(
            knowledge,
            repo=SessionRepo(),
            connections=pool.connection,
            saver=saver,
            approvals=FailingApprovalRepo(),
        )
        id = await service.create((knowledge.kb,), owner_id=TEST_OWNER)
        try:
            async with AsyncClient(
                transport=ASGITransport(app=make_app(service)), base_url="http://test"
            ) as client:
                result = await client.post(
                    f"/api/v1/sessions/{id}/messages", json={"message": "入库"}
                )
                assert result.status_code == 503, result.text
            async with pool.connection() as conn:
                row = await service.repo.get(conn, id)
                assert row.status == "needs_recovery"
                assert await service.approvals.get(conn, id) is None
                # 官方 checkpoint 已暂停，公开事务失败后不能对外报告可审批成功。
                assert await service.agent.pending(row.thread_id)
            assert not knowledge.imports and not service.busy
        finally:
            await cleanup(pool, saver, [id])


async def test_evidence_survives_approval_pause():
    from app.agent.tools.knowledge import create_knowledge_tools

    class EvidenceModel(ImportModel):
        async def _astream(self, messages, **kwargs):
            results = [m for m in messages if isinstance(m, ToolMessage)]
            if len(results) == 2:
                yield ChatGenerationChunk(message=AIMessageChunk(content="根据资料已入库 [1]。"))
                return
            if not results:
                name = "search_knowledge"
                args = {"knowledge_base_id": self.target, "query": "接入"}
            else:
                name = "import_knowledge"
                args = {
                    "proposal": {
                        "knowledge_base_id": self.target,
                        "title": "归档",
                        "content": "HTTP 接入。",
                        "source": "引用资料",
                    }
                }
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {"id": str(uuid4()), "name": name, "args": json.dumps(args), "index": 0}
                    ],
                )
            )

    knowledge = ImportKnowledge()
    tools = create_knowledge_tools(knowledge.search, knowledge.read_document)
    service, _, _ = import_service(
        knowledge, model=EvidenceModel(target=str(knowledge.kb)), extra_tools=tools
    )
    async with AsyncClient(
        transport=ASGITransport(app=make_app(service)), base_url="http://test"
    ) as client:
        id, url, approval = await propose(client, service, knowledge)
        result = await client.post(
            url + f"/approvals/{approval}/resume", json={"decision": "approve"}
        )
        assert result.status_code == 200, result.text
        assert result.json()["citations"][0]["chunk_id"] == str(knowledge.chunk)
        assert (
            list((await service.history(id, owner_id=TEST_OWNER))[-1].citations)
            == result.json()["citations"]
        )

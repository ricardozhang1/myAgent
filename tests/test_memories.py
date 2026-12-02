"""长期记忆 HTTP、官方 HITL 图与 PostgreSQL 持久化验收。"""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from auth_helpers import TEST_OWNER
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessageChunk, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGenerationChunk
from test_approvals import ImportModel, import_service
from test_sessions import MemoryRepo as SessionMemoryRepo
from test_sessions import live_client, make_app, parse_events

from app.agent.tools.memory import create_memory_tools
from app.core.dependencies import get_memory_service
from app.models.memory import Memory, MemoryProposal
from app.repos.memory_repo import MemoryRepo
from app.services.memory_service import MemoryService


class MemoryRows:
    def __init__(self):
        self.rows = {}

    async def create(self, conn, id, owner, content):
        self.rows.setdefault(id, (owner, Memory(id, content, datetime.now(UTC))))

    async def get(self, conn, id, owner):
        row = self.rows.get(id)
        return row[1] if row and row[0] == owner else None

    async def list(self, conn, owner, query, limit, offset):
        rows = [
            row[1]
            for row in self.rows.values()
            if row[0] == owner and query.lower() in row[1].content.lower()
        ]
        return list(reversed(rows))[offset : offset + limit]

    async def delete(self, conn, id, owner):
        if await self.get(conn, id, owner) is None:
            return False
        del self.rows[id]
        return True


class RememberModel(ImportModel):
    target: str = "unused"

    async def _astream(self, messages, **kwargs):
        human = next(m for m in reversed(messages) if isinstance(m, HumanMessage))
        if isinstance(messages[-1], ToolMessage):
            if messages[-1].name == "recall_memories":
                text = (
                    "按中文偏好回答" if json.loads(messages[-1].content)["memories"] else "无记忆"
                )
            else:
                text = "已拒绝" if messages[-1].status == "error" else "完成"
            yield ChatGenerationChunk(message=AIMessageChunk(content=text))
        else:
            recall = human.content == "回忆"
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "id": str(uuid4()),
                            "index": 0,
                            "name": "recall_memories" if recall else "remember",
                            "args": json.dumps(
                                {"query": ""}
                                if recall
                                else {"proposal": {"content": "偏好中文 MEMORY_PRIVATE"}}
                            ),
                        }
                    ],
                )
            )


def setup(memory=None, **kwargs):
    memory = memory or MemoryService(SessionMemoryRepo().connection, MemoryRows())
    tools = create_memory_tools(memory.save, memory.search)
    service, model, saver = import_service(model=RememberModel(), extra_tools=tools, **kwargs)
    service.memory = memory
    app = make_app(service)
    app.dependency_overrides[get_memory_service] = lambda: memory
    return app, service, memory, saver


async def test_memory_http_isolation_validation_and_delete():
    app, _, memory, _ = setup()
    from app.routers.authentication import authenticated_caller

    other = uuid4()
    foreign = await memory.save(MemoryProposal(content="foreign"), owner_id=other)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        for content in ["", " ", "x" * 1001]:
            assert (await c.post("/api/v1/memories", json={"content": content})).status_code == 422
        assert (
            await c.post("/api/v1/memories", json={"content": "x", "owner_id": str(other)})
        ).status_code == 422
        row = (await c.post("/api/v1/memories", json={"content": "中文 Python"})).json()
        base = "/api/v1/memories"
        assert len((await c.get(base, params={"query": "python"})).json()) == 1
        assert (await c.get(base, params={"limit": 21})).status_code == 422
        assert (await c.get(base, params={"offset": 1})).json() == []
        assert (await c.get(f"{base}/{foreign.id}")).status_code == 404
        assert (await c.delete(f"{base}/{foreign.id}")).status_code == 404
        app.dependency_overrides[authenticated_caller] = lambda: other
        assert (await c.get(f"{base}/{row['id']}")).status_code == 404
        app.dependency_overrides[authenticated_caller] = lambda: TEST_OWNER
        assert (await c.delete(f"{base}/{row['id']}")).status_code == 204
        assert (await c.get(base)).json() == []
        assert (await c.delete(f"{base}/{row['id']}")).status_code == 404


@pytest.mark.parametrize("decision", ["approve", "reject", "expired"])
async def test_memory_approval_and_restart(decision):
    app, service, memory, saver = setup()
    async with live_client(app) as c:
        sid = (await c.post("/api/v1/sessions", json={})).json()["session_id"]
        base = f"/api/v1/sessions/{sid}"
        response = await c.post(base + "/messages/stream", json={"message": "记住"})
        assert "MEMORY_PRIVATE" not in response.text
        events = parse_events(response.text)
        assert events[-1][0] == "interrupt", response.text
        aid = UUID(events[-1][1]["approval_id"])
        assert await memory.search(owner_id=TEST_OWNER) == []
    app2, _, _, _ = setup(memory, repo=service.repo, approvals=service.approvals, saver=saver)
    if decision == "expired":
        service.approvals.items[aid] = replace(
            service.approvals.items[aid], expires_at=datetime.now(UTC) - timedelta(seconds=1)
        )
    async with live_client(app2) as c:
        response = await c.post(
            base + f"/approvals/{aid}/resume/stream",
            json={"decision": "approve" if decision == "expired" else decision},
        )
        if decision == "expired":
            assert response.status_code == 410
        else:
            assert parse_events(response.text)[-1][0] == "done", response.text
            assert "MEMORY_PRIVATE" not in response.text
            assert (
                await c.post(base + f"/approvals/{aid}/resume", json={"decision": decision})
            ).status_code == 409
        rows = await memory.search(owner_id=TEST_OWNER)
        assert len(rows) == (1 if decision == "approve" else 0)
        if rows:
            assert rows[0].id == service.approvals.items[aid].document_id
            # 新会话可以读取；删除后新查询不可见。
            sid2 = (await c.post("/api/v1/sessions", json={})).json()["session_id"]
            response = await c.post(
                f"/api/v1/sessions/{sid2}/messages/stream", json={"message": "回忆"}
            )
            assert parse_events(response.text)[-1][0] == "done"
            assert parse_events(response.text)[-1][1]["answer"] == "按中文偏好回答"
            assert "MEMORY_PRIVATE" not in response.text
            await memory.delete(rows[0].id, owner_id=TEST_OWNER)
            response = await c.post(f"/api/v1/sessions/{sid2}/messages", json={"message": "回忆"})
            assert response.json()["answer"] == "无记忆"


@pytest.mark.integration
async def test_memory_postgres_rebuild():
    from test_session_postgres import database

    owner, other = uuid4(), uuid4()
    async with database() as (pool, saver):
        memory = MemoryService(pool.connection, MemoryRepo())
        row = await memory.save(MemoryProposal(content="偏好中文 PostgreSQL %_"), owner_id=owner)

    # 关闭原连接池后，用新连接池重建 Service，避免仅证明同池可读。
    async with database() as (pool, saver):
        memory = MemoryService(pool.connection, MemoryRepo())
        try:
            rebuilt = MemoryService(pool.connection, MemoryRepo())
            assert await rebuilt.get(row.id, owner_id=owner) == row
            assert len(await rebuilt.search("postgresql", owner_id=owner)) == 1
            assert len(await rebuilt.search("%_", owner_id=owner)) == 1
            assert await rebuilt.search(owner_id=other) == []
            assert (
                await rebuilt.save(
                    MemoryProposal(content=row.content), owner_id=owner, memory_id=row.id
                )
            ).id == row.id
        finally:
            await memory.delete(row.id, owner_id=owner)
        assert await memory.search(owner_id=owner) == []


async def test_memory_real_bearer_authentication():
    from hashlib import sha256

    from app.core.dependencies import get_auth_service
    from app.routers.authentication import authenticated_caller
    from app.services.auth_service import AuthService

    app, _, _, _ = setup()
    del app.dependency_overrides[authenticated_caller]
    app.dependency_overrides[get_auth_service] = lambda: AuthService(
        {sha256(b"alice-token").hexdigest(): TEST_OWNER}
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        for method, path in [
            ("get", ""),
            ("post", ""),
            ("get", f"/{uuid4()}"),
            ("delete", f"/{uuid4()}"),
        ]:
            assert (
                await c.request(
                    method,
                    "/api/v1/memories" + path,
                    json={"content": "x"} if method == "post" else None,
                )
            ).status_code == 401
        assert (
            await c.post(
                "/api/v1/memories",
                json={"content": "explicit"},
                headers={"Authorization": "Bearer alice-token"},
            )
        ).status_code == 201


@pytest.mark.integration
@pytest.mark.parametrize("decision", ["approve", "reject"])
async def test_memory_postgres_pending_rebuild(decision):
    from test_session_postgres import cleanup, database

    from app.repos.approval_repo import ApprovalRepo
    from app.repos.session_repo import SessionRepo

    async with database() as (pool, saver):
        memory = MemoryService(pool.connection, MemoryRepo())
        app, _, _, _ = setup(
            memory,
            connections=pool.connection,
            repo=SessionRepo(),
            approvals=ApprovalRepo(),
            saver=saver,
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            sid = (await c.post("/api/v1/sessions", json={})).json()["session_id"]
            base = f"/api/v1/sessions/{sid}"
            response = await c.post(base + "/messages", json={"message": "记住"})
            assert response.status_code == 202, response.text
            aid = response.json()["approval_id"]
    # 新连接池、saver、图和 Service，消费真实持久化 pending 中断。
    async with database() as (pool, saver):
        memory = MemoryService(pool.connection, MemoryRepo())
        app, service, _, _ = setup(
            memory,
            connections=pool.connection,
            repo=SessionRepo(),
            approvals=ApprovalRepo(),
            saver=saver,
        )
        await service.recover()
        memory_id = None
        ids = [UUID(sid)]
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
                approval = (await c.get(base + f"/approvals/{aid}")).json()
                memory_id = UUID(approval["document_id"])
                response = await c.post(
                    base + f"/approvals/{aid}/resume", json={"decision": decision}
                )
                assert response.status_code == 200, response.text
                rows = await memory.search("MEMORY_PRIVATE", owner_id=TEST_OWNER)
                assert len(rows) == (1 if decision == "approve" else 0)
                if decision == "approve":
                    assert rows[0].id == memory_id
                    sid2 = (await c.post("/api/v1/sessions", json={})).json()["session_id"]
                    ids.append(UUID(sid2))
                    response = await c.post(
                        f"/api/v1/sessions/{sid2}/messages", json={"message": "回忆"}
                    )
                    assert response.status_code == 200, response.text
                    assert response.json()["answer"] == "按中文偏好回答"
                    await memory.delete(memory_id, owner_id=TEST_OWNER)
                    memory_id = None
                    response = await c.post(
                        f"/api/v1/sessions/{sid2}/messages", json={"message": "回忆"}
                    )
                    assert response.status_code == 200, response.text
                    assert response.json()["answer"] == "无记忆"
                assert (
                    await c.post(base + f"/approvals/{aid}/resume", json={"decision": decision})
                ).status_code == 409
        finally:
            if decision == "approve" and memory_id is not None:
                await memory.delete(memory_id, owner_id=TEST_OWNER)
            await cleanup(pool, saver, ids)

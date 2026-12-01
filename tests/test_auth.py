"""M6：真实 Bearer 依赖、双调用者 HTTP/Agent 隔离与持久化。"""

from dataclasses import replace
from hashlib import sha256
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from test_sessions import live_client, make_service, parse_events

from app.core.config import Settings
from app.core.dependencies import get_auth_service, get_knowledge_service, get_session_service
from app.main import create_app
from app.services.auth_service import AuthService

ALICE = UUID("11111111-1111-4111-8111-111111111111")
BOB = UUID("22222222-2222-4222-8222-222222222222")
TOKENS = {sha256(b"test-alice").hexdigest(): ALICE, sha256(b"test-bob").hexdigest(): BOB}
A = {"Authorization": "Bearer test-alice"}
B = {"Authorization": "Bearer test-bob"}


def auth_app(service, knowledge=None, tokens=None):
    app = create_app(Settings(_env_file=None))
    app.dependency_overrides[get_auth_service] = lambda: AuthService(
        TOKENS if tokens is None else tokens
    )
    app.dependency_overrides[get_session_service] = lambda: service
    if knowledge is not None:
        app.dependency_overrides[get_knowledge_service] = lambda: knowledge
    return app


@pytest.mark.parametrize(
    "header", [None, "Basic test-alice", "Bearer wrong", "Bearer", "Bearer test-alice extra"]
)
async def test_auth_required_before_business(tmp_path, header):
    service, model = make_service(tmp_path)
    app = auth_app(service, object())
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"Authorization": header} if header else {"X-User-ID": str(ALICE)}
        id = uuid4()
        paths = [
            ("POST", "/api/v1/sessions?token=test-alice", {}),
            ("GET", f"/api/v1/sessions/{id}/messages", None),
            ("POST", f"/api/v1/sessions/{id}/messages", {"message": "x"}),
            ("POST", f"/api/v1/sessions/{id}/messages/stream", {"message": "x"}),
            ("POST", "/api/v1/knowledge-bases", {"name": "x"}),
            ("POST", f"/api/v1/knowledge-bases/{id}/documents", {"title": "x", "content": "x"}),
            ("GET", f"/api/v1/knowledge-bases/{id}/documents/{id}", None),
            ("POST", f"/api/v1/knowledge-bases/{id}/documents/{id}/index", None),
            ("DELETE", f"/api/v1/knowledge-bases/{id}/documents/{id}", None),
            ("POST", f"/api/v1/knowledge-bases/{id}/search", {"query": "x"}),
        ]
        for method, path, body in paths:
            result = await client.request(method, path, json=body, headers=headers)
            assert result.status_code == 401, result.text
            assert result.headers["www-authenticate"] == "Bearer"
            assert result.json()["detail"]["code"] == "unauthenticated"
            assert not service.repo.sessions and not service.repo.turns
            assert "test-alice" not in result.text


async def test_auth_unconfigured_and_openapi():
    from fastapi.testclient import TestClient

    with TestClient(create_app(Settings(_env_file=None))) as client:
        assert client.get("/health").status_code == 200
        response = client.post("/api/v1/sessions", json={}, headers=A)
        assert response.status_code == 503
        assert response.json()["detail"]["code"] == "auth_not_configured"
        schema = client.get("/openapi.json").json()
        assert schema["components"]["securitySchemes"]["BearerAuth"]["scheme"] == "bearer"
        resume = schema["paths"][
            "/api/v1/sessions/{session_id}/approvals/{approval_id}/resume/stream"
        ]["post"]
        assert "text/event-stream" in resume["responses"]["200"]["content"]
        assert "application/json" in resume["responses"]["410"]["content"]
        assert (
            "202" in schema["paths"]["/api/v1/sessions/{session_id}/messages"]["post"]["responses"]
        )

        for path, operations in schema["paths"].items():
            for operation in operations.values():
                if path.startswith("/api/"):
                    assert operation["security"] == [{"BearerAuth": []}]
                else:
                    assert "security" not in operation


async def test_session_owner_http_sse_and_rotation(tmp_path):
    service, _ = make_service(tmp_path)
    app = auth_app(service)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        root = "/api/v1/sessions"
        spoofed = await client.post(root, json={"owner_id": str(BOB)}, headers=A)
        assert spoofed.status_code == 422
        id = UUID((await client.post(root, json={}, headers=A)).json()["session_id"])
        assert service.repo.sessions[id].owner_id == ALICE
        url = f"{root}/{id}/messages"
        first = await client.post(url, json={"message": "hello"}, headers=A)
        assert first.status_code == 200
        baseline = (await client.get(url, headers=A)).json()
        for suffix in ["", "/stream"]:
            response = await client.post(url + suffix, json={"message": "stolen"}, headers=B)
            assert response.status_code == 404
            assert response.headers["content-type"].startswith("application/json")
            assert response.json()["detail"]["code"] == "session_not_found"
        assert (await client.get(url, headers=B)).status_code == 404
        assert (await client.get(url, headers=A)).json() == baseline
        assert len(service.repo.turns) == 1
        # 对方不能观察正在运行的会话状态，也不能释放其执行锁。
        service.busy.add(id)
        assert (await client.post(url, json={"message": "x"}, headers=B)).status_code == 404
        assert (await client.post(url, json={"message": "x"}, headers=A)).status_code == 409
        assert id in service.busy
        service.busy.remove(id)
        own = (await client.post(root, json={}, headers=B)).json()["session_id"]
        result = await client.post(f"{root}/{own}/messages", json={"message": "hello"}, headers=B)
        assert result.json()["answer"].endswith("第1轮")
        # 换 token 不改变主体身份，已撤下 token 失效。
        rotated = {sha256(b"test-alice-new").hexdigest(): ALICE}
        app.dependency_overrides[get_auth_service] = lambda: AuthService(rotated)
        assert (await client.get(url, headers=A)).status_code == 401
        assert (
            await client.get(url, headers={"Authorization": "Bearer test-alice-new"})
        ).json() == baseline
        # 旧数据未归属时任何已认证主体都无法读取。
        service.repo.sessions[id] = replace(service.repo.sessions[id], owner_id=None)
        assert (
            await client.get(url, headers={"Authorization": "Bearer test-alice-new"})
        ).status_code == 404


async def test_live_authenticated_sse(tmp_path):
    service, _ = make_service(tmp_path)
    id = await service.create(owner_id=ALICE)
    async with live_client(auth_app(service)) as client:
        url = f"/api/v1/sessions/{id}/messages/stream"
        missing = await client.post(url, json={"message": "hello"})
        assert missing.status_code == 401 and "event:" not in missing.text
        denied = await client.post(url, json={"message": "hello"}, headers=B)
        assert denied.status_code == 404 and "event:" not in denied.text
        result = await client.post(url, json={"message": "hello"}, headers=A)
        events = parse_events(result.text)
        assert events[0][0] == "start" and events[-1][0] == "done"
        assert "test-alice" not in result.text and str(ALICE) not in result.text
        assert len(await service.history(id, owner_id=ALICE)) == 2


@pytest.mark.integration
async def test_auth_postgres_application_rebuild(tmp_path, monkeypatch):
    import os

    from test_session_postgres import cleanup, database
    from test_sessions import ScriptModel

    monkeypatch.setattr("app.core.dependencies.create_chat_model", lambda _: ScriptModel())
    async with database() as (pool, saver):
        settings = Settings(
            _env_file=None,
            database_url=os.environ["MYAGENT_TEST_DATABASE_URL"],
            auth_tokens=TOKENS,
            llm_base_url="http://localhost:1/v1",
            llm_api_key="test",
            llm_model="scripted",
        )
        id = None
        try:
            for iteration in range(2):
                app = create_app(settings)
                async with (
                    app.router.lifespan_context(app),
                    AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
                ):
                    if id is None:
                        id = UUID(
                            (await client.post("/api/v1/sessions", json={}, headers=A)).json()[
                                "session_id"
                            ]
                        )
                    url = f"/api/v1/sessions/{id}/messages"
                    assert (await client.get(url, headers=B)).status_code == 404
                    response = await client.post(url, json={"message": "hello"}, headers=A)
                    assert response.status_code == 200, response.text
                    assert response.json()["answer"].endswith(f"第{iteration + 1}轮")
                    async with pool.connection() as conn:
                        assert (
                            await app.state.session_service.repo.get(conn, id)
                        ).owner_id == ALICE
                        assert len((await client.get(url, headers=A)).json()["messages"]) == 2 * (
                            iteration + 1
                        )
        finally:
            if id is not None:
                await cleanup(pool, saver, [id])


@pytest.mark.integration
async def test_knowledge_owner_http_and_agent_boundaries():
    from test_knowledge_storage import knowledge as real_knowledge
    from test_rag import RagModel, rag_service

    from app.models.session import KnowledgeContext
    from app.services.knowledge_service import KnowledgeError

    async with real_knowledge() as (knowledge, pool, _, kb_ids):
        kb = await knowledge.create("alice", owner_id=ALICE)
        kb_ids.append(kb)
        other = await knowledge.create("bob", owner_id=BOB)
        kb_ids.append(other)
        doc = await knowledge.import_document(
            kb, "title", "服务接入。" * 300, "source", owner_id=ALICE
        )
        service = rag_service(knowledge)
        app = auth_app(service, knowledge)
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                created_base = await client.post(
                    "/api/v1/knowledge-bases", json={"name": "bob-http"}, headers=B
                )
                assert created_base.status_code == 201, created_base.text
                bob_kb = UUID(created_base.json()["knowledge_base_id"])
                kb_ids.append(bob_kb)
                assert (await knowledge.base(bob_kb, owner_id=BOB)).owner_id == BOB
                root = f"/api/v1/knowledge-bases/{kb}"
                requests = [
                    ("POST", root + "/documents", {"title": "evil", "content": "overwrite"}),
                    ("GET", root + f"/documents/{doc.id}", None),
                    ("POST", root + f"/documents/{doc.id}/index", None),
                    ("DELETE", root + f"/documents/{doc.id}", None),
                    ("POST", root + "/search", {"query": "服务"}),
                ]
                knowledge.busy.add(doc.id)
                for method, url, body in requests:
                    response = await client.request(method, url, json=body, headers=B)
                    assert response.status_code == 404, response.text
                    assert response.json()["detail"]["code"] == "knowledge_base_not_found"
                    assert "document_id" not in response.json()["detail"]
                assert doc.id in knowledge.busy
                knowledge.busy.remove(doc.id)
                assert (await client.get(root + f"/documents/{doc.id}", headers=A)).json()[
                    "status"
                ] == "ready"
                assert (
                    await client.post(root + "/search", json={"query": "服务"}, headers=A)
                ).json()["results"]
                for headers, scope in [(B, kb), (A, other)]:
                    denied = await client.post(
                        "/api/v1/sessions",
                        json={"knowledge_base_ids": [str(scope)]},
                        headers=headers,
                    )
                    assert denied.status_code == 404
                created = await client.post(
                    "/api/v1/sessions", json={"knowledge_base_ids": [str(kb)]}, headers=A
                )
                id = UUID(created.json()["session_id"])
                response = await client.post(
                    f"/api/v1/sessions/{id}/messages", json={"message": "read"}, headers=A
                )
                assert response.status_code == 200, response.text
                assert response.json()["citations"][0]["knowledge_base_id"] == str(kb)
                # 即使调用工具时伪造了会话范围，知识 Service 也会复核主体归属。
                graph_service = rag_service(knowledge, model=RagModel(forbidden=str(other)))
                context = KnowledgeContext((other,), ((str(other), "bob"),), owner_id=ALICE)
                with pytest.raises(KnowledgeError) as denied:
                    _ = [
                        e async for e in graph_service.agent.stream(str(uuid4()), "escape", context)
                    ]
                assert denied.value.code == "knowledge_base_not_found"
                # 锚点补读同样复核归属，不只依赖范围 UUID。
                rows = await knowledge.search(kb, "服务", 5, owner_id=ALICE)
                with pytest.raises(KnowledgeError):
                    await knowledge.read_document(kb, doc.id, rows[0].chunk_id, (kb,), owner_id=BOB)
                # 旧库无归属后，已保存的会话范围在开流前也必须被拒绝。
                async with pool.connection() as conn:
                    await conn.execute(
                        "UPDATE knowledge_bases SET owner_id = NULL WHERE id = %s", (kb,)
                    )
                denied = await client.post(
                    f"/api/v1/sessions/{id}/messages/stream", json={"message": "read"}, headers=A
                )
                assert denied.status_code == 404 and "event:" not in denied.text
                assert len(await service.history(id, owner_id=ALICE)) == 2
        finally:
            knowledge.busy.discard(doc.id)

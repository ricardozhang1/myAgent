"""M7 HTTP 管理、隔离与删除边界；真实存储用例显式使用隔离环境。"""

import asyncio
from dataclasses import replace
from uuid import UUID, uuid4

import httpx
import pytest
from auth_helpers import TEST_OWNER, authorize_test_app
from pymilvus import MilvusException
from test_approvals import ImportKnowledge, import_service
from test_knowledge_storage import knowledge
from test_session_postgres import cleanup
from test_sessions import MemoryRepo, make_app, make_service

from app.core.config import Settings
from app.core.dependencies import get_knowledge_service, get_session_service
from app.main import create_app
from app.repos.session_repo import SessionRepo
from app.routers.authentication import authenticated_caller
from app.services.session_service import SessionService


class ManagementRepo(MemoryRepo):
    async def list_owned(self, conn, owner_id, query, limit, offset):
        return [
            s
            for s in reversed(list(self.sessions.values()))
            if s.owner_id == owner_id and s.status != "deleted" and query.lower() in s.name.lower()
        ][offset : offset + limit]

    async def rename(self, conn, id, name):
        self.sessions[id] = replace(self.sessions[id], name=name)


async def test_management_validation_and_auth():
    app = create_app(Settings(_env_file=None))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as c:
            for url in ("/api/v1/sessions", "/api/v1/knowledge-bases"):
                assert (await c.get(url)).status_code == 503
            authorize_test_app(app)
            for url in (
                "/api/v1/sessions",
                "/api/v1/knowledge-bases",
                f"/api/v1/knowledge-bases/{uuid4()}/documents",
            ):
                for params in ({"limit": 101}, {"offset": -1}, {"sort": "anything"}):
                    assert (await c.get(url, params=params)).status_code == 422
            assert (
                await c.patch(f"/api/v1/sessions/{uuid4()}", json={"name": " "})
            ).status_code == 422
            assert (
                await c.patch(
                    f"/api/v1/knowledge-bases/{uuid4()}/documents/{uuid4()}",
                    json={"title": "ok", "source": "", "content": "changed"},
                )
            ).status_code == 422


async def test_session_management_and_deleted_execution(tmp_path):
    repo = ManagementRepo()
    service, _ = make_service(tmp_path, repo=repo)
    app = make_app(service)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        root = "/api/v1/sessions"
        ids = [await service.create(owner_id=TEST_OWNER) for _ in range(2)]
        await service.create(owner_id=uuid4())
        response = (await c.get(root, params={"limit": 1})).json()
        assert len(response["items"]) == 1 and response["has_more"]
        assert "thread_id" not in response["items"][0]
        url = f"{root}/{ids[0]}"
        assert (await c.patch(url, json={"name": " 测试会话 "})).status_code == 204
        assert (await c.get(root, params={"query": "测试"})).json()["items"][0][
            "name"
        ] == "测试会话"
        async with service.prepare(ids[0], "hi", owner_id=TEST_OWNER) as turn:
            assert (await c.delete(url)).status_code == 409
            assert (await c.patch(url, json={"name": "busy"})).status_code == 409
            _ = [e async for e in service.execute(turn)]
        assert (await c.delete(url)).status_code == 204
        assert (await c.delete(url)).status_code == 204
        assert (await c.get(url + "/messages")).status_code == 404
        for suffix in ("/messages", "/messages/stream"):
            assert (await c.post(url + suffix, json={"message": "again"})).status_code == 404
        assert len((await c.get(root)).json()["items"]) == 1
        assert len(repo.turns) == 1  # 逻辑删除保留公开记录，不新增执行。
        app.dependency_overrides[authenticated_caller] = lambda: uuid4()
        assert (await c.delete(url)).status_code == 404
        assert (await c.get(root)).json()["items"] == []


async def test_pending_session_cannot_be_managed():
    service, _, _ = import_service(ImportKnowledge())
    id = await service.create((service.knowledge.kb,), owner_id=TEST_OWNER)
    app = make_app(service)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        url = f"/api/v1/sessions/{id}"
        assert (await c.post(url + "/messages", json={"message": "import"})).status_code == 202
        assert (await c.delete(url)).status_code == 409
        assert (await c.patch(url, json={"name": "pending"})).status_code == 409
        assert (await c.get(url + "/approval")).json()["status"] == "pending"


@pytest.mark.integration
async def test_postgres_milvus_management_rebuild_and_cleanup():
    async with knowledge() as (ks, pool, model, kb_ids):
        sessions = SessionService(pool.connection, SessionRepo(), None, knowledge=ks)
        app = create_app(Settings(_env_file=None))
        authorize_test_app(app)
        app.dependency_overrides[get_session_service] = lambda: sessions
        app.dependency_overrides[get_knowledge_service] = lambda: ks
        session_ids = []
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as c:
            root = "/api/v1/knowledge-bases"
            for name in ("first", "second"):
                r = await c.post(root, json={"name": name})
                assert r.status_code == 201, r.text
                kb_ids.append(UUID(r.json()["knowledge_base_id"]))
            kb = kb_ids[0]
            url = f"{root}/{kb}"
            try:
                page = (await c.get(root, params={"limit": 1})).json()
                assert page["has_more"] and page["items"][0]["knowledge_base_id"] == str(kb_ids[1])
                assert (await c.get(root, params={"offset": 1, "limit": 1})).json()["items"][0][
                    "knowledge_base_id"
                ] == str(kb)
                assert (await c.patch(url, json={"name": "renamed%"})).status_code == 200
                assert len((await c.get(root, params={"query": "%"})).json()["items"]) == 1
                doc = await ks.import_document(
                    kb, "old title", "服务管理测试正文", "old source", owner_id=TEST_OWNER
                )
                doc_url = f"{url}/documents/{doc.id}"
                assert (
                    await c.patch(doc_url, json={"title": "new title", "source": "new source"})
                ).status_code == 200
                page = (
                    await c.get(url + "/documents", params={"query": "new", "status": "ready"})
                ).json()
                assert len(page["items"]) == 1 and "content" not in page["items"][0]
                assert (await ks.search(kb, "服务", 5, owner_id=TEST_OWNER))[0].title == "new title"
                sid = await sessions.create((kb,), owner_id=TEST_OWNER)
                session_ids.append(sid)
                surl = f"/api/v1/sessions/{sid}"
                assert (await c.patch(surl, json={"name": "persistent"})).status_code == 204
                session_page = (
                    await c.get("/api/v1/sessions", params={"query": "persistent"})
                ).json()
                assert session_page["items"][0]["session_id"] == str(sid)
                assert (await c.delete(url)).status_code == 409
                app.dependency_overrides[authenticated_caller] = lambda: uuid4()
                assert (await c.get(root)).json()["items"] == []
                assert (await c.get("/api/v1/sessions")).json()["items"] == []
                for endpoint, method, body in (
                    (url + "/documents", "get", None),
                    (url, "delete", None),
                    (url, "patch", {"name": "evil"}),
                    (doc_url, "patch", {"title": "evil", "source": ""}),
                    (surl, "delete", None),
                ):
                    r = await c.request(method, endpoint, **({"json": body} if body else {}))
                    assert r.status_code == 404, r.text
                authorize_test_app(app)
                assert (await c.delete(surl)).status_code == 204
                # 在途导入阻止整库删除，完成后可重试。
                model.gate = asyncio.Event()
                task = asyncio.create_task(
                    ks.import_document(kb, "inflight", "other", "", owner_id=TEST_OWNER)
                )
                try:
                    for _ in range(100):
                        if ks.base_users.get(kb):
                            break
                        await asyncio.sleep(0.01)
                    assert (await c.delete(url)).status_code == 409
                finally:
                    model.gate.set()
                    await task
                # 真向量已存在；清理错误须返回失败并撤回 PG 可见性。
                original = ks.vectors.drop

                async def fail_drop(base):
                    raise MilvusException(message="test unavailable")

                ks.vectors.drop = fail_drop
                assert (await c.delete(url)).status_code == 503
                assert (await c.get(root, params={"query": "renamed"})).json()["items"][0][
                    "status"
                ] == "delete_failed"
                assert (await c.post(url + "/search", json={"query": "服务"})).status_code == 409
                ks.vectors.drop = original
                assert (await c.delete(url)).status_code == 204
                assert (await c.delete(url)).status_code == 204
                assert (await c.get(url + "/documents")).status_code == 404
                async with pool.connection() as conn:
                    base = await ks.repo.base(conn, kb)
                    assert base.status == "deleted"
                    assert (await ks.repo.document(conn, kb, doc.id)).content == "服务管理测试正文"
                assert not await ks.vectors.client.has_collection(
                    collection_name=base.index_config["collection"]
                )
                rebuilt = SessionService(pool.connection, SessionRepo(), None, knowledge=ks)
                assert await rebuilt.list_owned("persistent", 10, 0, owner_id=TEST_OWNER) == []
                assert (await c.get(root, params={"query": "renamed"})).json()["items"] == []
            finally:
                # 清理仅本测试资源；checkpoint 留存边界由原会话测试覆盖。
                from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

                await cleanup(pool, AsyncPostgresSaver(pool), session_ids)


@pytest.mark.integration
async def test_deleted_session_keeps_checkpoint_and_history_across_pool_rebuild(tmp_path):
    from test_session_postgres import database

    from app.services.session_service import SessionError

    async with database() as (pool, saver):
        service, _ = make_service(
            tmp_path, repo=SessionRepo(), connections=pool.connection, saver=saver
        )
        id = await service.create(owner_id=TEST_OWNER)
        try:
            async with service.prepare(id, "hi", owner_id=TEST_OWNER) as turn:
                _ = [event async for event in service.execute(turn)]
            async with pool.connection() as conn:
                thread = (await service.repo.get(conn, id)).thread_id
            await service.manage(id, owner_id=TEST_OWNER)
            async with database() as (pool2, saver2):
                rebuilt = SessionService(pool2.connection, SessionRepo(), None)
                await rebuilt.recover()
                with pytest.raises(SessionError) as error:
                    await rebuilt.history(id, owner_id=TEST_OWNER)
                assert error.value.code == "session_not_found"
                assert await saver2.aget_tuple({"configurable": {"thread_id": thread}}) is not None
                async with pool2.connection() as conn:
                    assert len(await rebuilt.repo.history(conn, id)) == 2
                    assert (await rebuilt.repo.get(conn, id)).status == "deleted"
        finally:
            await cleanup(pool, saver, [id])

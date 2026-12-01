"""仅对显式配置的独立 PostgreSQL 执行会话与 checkpoint 集成测试。"""

import os
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest
from auth_helpers import TEST_OWNER
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import errors
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from test_sessions import make_service

from app.repos.session_repo import SessionRepo
from app.services.session_service import SessionError

pytestmark = pytest.mark.integration


@asynccontextmanager
async def database():
    url = os.environ.get("MYAGENT_TEST_DATABASE_URL")
    if not url:
        pytest.skip("需要独立 MYAGENT_TEST_DATABASE_URL，先运行业务迁移")
    async with AsyncConnectionPool(
        url,
        open=False,
        min_size=0,
        max_size=4,
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
        },
    ) as pool:
        saver = AsyncPostgresSaver(pool)
        await saver.setup()
        yield pool, saver


async def execute(service, id, message):
    async with service.prepare(id, message, owner_id=TEST_OWNER) as turn:
        return [event async for event in service.execute(turn)]


async def cleanup(pool, saver, ids):
    repo = SessionRepo()
    async with pool.connection() as connection:
        for id in ids:
            session = await repo.get(connection, id)
            if session:
                await saver.adelete_thread(session.thread_id)
                await connection.execute(
                    "DELETE FROM knowledge_approvals WHERE turn_id IN "
                    "(SELECT id FROM turns WHERE session_id = %s)",
                    (id,),
                )
                await connection.execute("DELETE FROM turns WHERE session_id = %s", (id,))
                await connection.execute("DELETE FROM sessions WHERE id = %s", (id,))


async def test_postgres_rebuild_history_recovery_and_constraints(tmp_path):
    async with database() as (pool, saver):
        service, _ = make_service(
            tmp_path, repo=SessionRepo(), connections=pool.connection, saver=saver
        )
        ids = [await service.create(owner_id=TEST_OWNER) for _ in range(2)]
        try:
            assert (await execute(service, ids[0], "hi"))[-1].data["answer"] == "你好\n第1轮"
            # 新连接池与新官方 saver/图模拟应用资源销毁后重建，不复用 Agent 内存。
            async with database() as (pool2, saver2):
                rebuilt, _ = make_service(
                    tmp_path, repo=SessionRepo(), connections=pool2.connection, saver=saver2
                )
                await rebuilt.recover()
                assert [m.content for m in await rebuilt.history(ids[0], owner_id=TEST_OWNER)] == [
                    "hi",
                    "你好\n第1轮",
                ]
                assert (await execute(rebuilt, ids[0], "hi again"))[-1].data[
                    "answer"
                ] == "你好\n第2轮"
                assert (await execute(rebuilt, ids[1], "other"))[-1].data["answer"] == "你好\n第1轮"
            # 模拟进程退出留下的 running，在启动恢复时失败并阻断发送。
            async with pool.connection() as connection:
                await service.repo.start(connection, uuid4(), ids[0], 3, "interrupted")
            await service.recover()
            with pytest.raises(SessionError, match="创建新会话"):
                async with service.prepare(ids[0], "retry", owner_id=TEST_OWNER):
                    pass
            assert len(await service.history(ids[0], owner_id=TEST_OWNER)) == 4
            async with pool.connection() as connection:
                with pytest.raises(errors.UniqueViolation):
                    await service.repo.start(connection, uuid4(), ids[0], 1, "duplicate")
                with pytest.raises(errors.ForeignKeyViolation):
                    await service.repo.start(connection, uuid4(), uuid4(), 1, "unknown")
                with pytest.raises(errors.CheckViolation):
                    await connection.execute(
                        "UPDATE sessions SET status = 'bad' WHERE id = %s", (ids[0],)
                    )
                with pytest.raises(errors.CheckViolation):
                    await connection.execute(
                        "UPDATE turns SET citations = '{}' WHERE session_id = %s", (ids[0],)
                    )
                with pytest.raises(errors.CheckViolation):
                    await connection.execute(
                        "UPDATE turns SET finished_at = NULL WHERE session_id = %s", (ids[0],)
                    )
        finally:
            await cleanup(pool, saver, ids)


async def test_public_commit_failure_has_no_success_history(tmp_path):
    class FailingCommitRepo(SessionRepo):
        async def complete(self, connection, id, answer, citations):
            await super().complete(connection, id, answer, citations)
            # 真正的 PostgreSQL 事务错误，验证 complete 回滚，非模拟提交成功。
            await connection.execute("SELECT 1 / 0")

    async with database() as (pool, saver):
        service, _ = make_service(
            tmp_path, repo=FailingCommitRepo(), connections=pool.connection, saver=saver
        )
        id = await service.create(owner_id=TEST_OWNER)
        try:
            with pytest.raises(SessionError) as error:
                await execute(service, id, "hello")
            assert error.value.code == "storage_unavailable"
            assert await service.history(id, owner_id=TEST_OWNER) == []
            async with pool.connection() as connection:
                assert (await service.repo.get(connection, id)).status == "needs_recovery"
                cursor = await connection.execute(
                    "SELECT status FROM turns WHERE session_id = %s", (id,)
                )
                assert (await cursor.fetchone())["status"] == "failed"
            assert not service.busy
        finally:
            await cleanup(pool, saver, [id])


async def test_postgres_http_stream_disconnect_cleanup(tmp_path):
    import asyncio

    from test_sessions import live_client, make_app, read_event

    async with database() as (pool, saver):
        service, model = make_service(
            tmp_path, repo=SessionRepo(), connections=pool.connection, saver=saver
        )
        id = await service.create(owner_id=TEST_OWNER)
        try:
            async with live_client(make_app(service)) as c:
                url = f"/api/v1/sessions/{id}/messages"
                async with c.stream("POST", url + "/stream", json={"message": "wait"}) as response:
                    lines = response.aiter_lines()
                    assert (await read_event(lines))[0] == "start"
                    assert (await read_event(lines))[0] == "delta"
                await asyncio.wait_for(model.cancelled.wait(), 2)
                for _ in range(100):
                    if not service.busy:
                        break
                    await asyncio.sleep(0.01)
                assert not service.busy
                assert (await c.get(url)).json()["messages"] == []
                assert (await c.post(url, json={"message": "again"})).status_code == 409
            async with pool.connection() as connection:
                assert (await service.repo.get(connection, id)).status == "needs_recovery"
                cursor = await connection.execute(
                    "SELECT status, error_code FROM turns WHERE session_id = %s", (id,)
                )
                assert await cursor.fetchone() == {
                    "status": "failed",
                    "error_code": "execution_cancelled",
                }
        finally:
            await cleanup(pool, saver, [id])

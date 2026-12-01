"""确定性 embedding 驱动真实 PG/Milvus 与 HTTP，不代表语义检索质量。"""

import asyncio
import os
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

import httpx
import pytest
from auth_helpers import TEST_OWNER, authorize_test_app
from fastapi import FastAPI
from langchain_core.embeddings import Embeddings
from psycopg import errors
from pymilvus import AsyncMilvusClient, MilvusException
from test_session_postgres import database

from app.core.dependencies import get_knowledge_service
from app.repos.knowledge_repo import KnowledgeRepo
from app.repos.vector_repo import VectorRepo
from app.routers.knowledge_router import router
from app.services.knowledge_service import KnowledgeError, KnowledgeService

pytestmark = pytest.mark.integration


class DeterministicEmbeddings(Embeddings):
    dimension = 2
    gate = None

    def embed_documents(self, texts):
        return [[1.0, 0.2] if "服务" in text else [0.2, 1.0] for text in texts]

    def embed_query(self, text):
        return self.embed_documents([text])[0]

    async def aembed_documents(self, texts):
        if self.gate is not None:
            await self.gate.wait()
        return [v[: self.dimension] for v in self.embed_documents(texts)]

    async def aembed_query(self, text):
        return (await self.aembed_documents([text]))[0]


@asynccontextmanager
async def knowledge():
    uri = os.environ.get("MYAGENT_TEST_MILVUS_URI")
    if not uri:
        pytest.skip("需要独立 MYAGENT_TEST_MILVUS_URI")
    async with database() as (pool, _):
        client = AsyncMilvusClient(uri=uri, timeout=10)
        model = DeterministicEmbeddings()
        service = KnowledgeService(
            pool.connection,
            KnowledgeRepo(),
            VectorRepo(client),
            model,
            {"provider": "test", "model": "deterministic-v1"},
            2,
        )
        ids = []
        try:
            yield service, pool, model, ids
        finally:
            for id in ids:
                # 测试清理按本测试生成的 ID 读取，不依赖资源所有者。
                async with pool.connection() as conn:
                    kb = await service.repo.base(conn, id)
                if await client.has_collection(collection_name=kb.index_config["collection"]):
                    await client.drop_collection(collection_name=kb.index_config["collection"])
                async with pool.connection() as conn:
                    await conn.execute(
                        "DELETE FROM chunks WHERE document_id IN "
                        "(SELECT id FROM documents WHERE knowledge_base_id = %s)",
                        (id,),
                    )
                    await conn.execute("DELETE FROM documents WHERE knowledge_base_id = %s", (id,))
                    await conn.execute("DELETE FROM knowledge_bases WHERE id = %s", (id,))
            await client.close()


async def test_http_import_search_scope_delete_and_constraints():
    async with knowledge() as (service, pool, _, ids):
        app = FastAPI()
        app.include_router(router)
        authorize_test_app(app)
        app.dependency_overrides[get_knowledge_service] = lambda: service
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as c:
            root = "/api/v1/knowledge-bases"
            for _ in range(2):
                r = await c.post(root, json={"name": "测试知识库"})
                assert r.status_code == 201, r.text
                ids.append(UUID(r.json()["knowledge_base_id"]))
            url = f"{root}/{ids[0]}"
            assert (await c.post(url + "/search", json={"query": "服务"})).json() == {"results": []}
            r = await c.post(
                url + "/documents",
                json={"title": "接入", "content": "服务配置说明。" * 220, "source": "来源"},
            )
            assert r.status_code == 201, r.text
            doc_id = UUID(r.json()["document_id"])
            assert r.json()["status"] == "ready"
            doc_url = url + f"/documents/{doc_id}"
            results = (await c.post(url + "/search", json={"query": "服务"})).json()["results"]
            assert results and all(row["document_id"] == str(doc_id) for row in results)
            assert all(row["source"] == "来源" and row["content"] for row in results)
            assert (await c.post(f"{root}/{ids[1]}/search", json={"query": "服务"})).json()[
                "results"
            ] == []
            assert (await c.get(f"{root}/{ids[1]}/documents/{doc_id}")).status_code == 404
            async with pool.connection() as conn:
                chunks = await service.repo.chunks(conn, doc_id)
                with pytest.raises(errors.UniqueViolation):
                    await conn.execute(
                        "INSERT INTO chunks (id,document_id,chunk_index,content,index_version) "
                        "VALUES (%s,%s,0,'x',1)",
                        (uuid4(), doc_id),
                    )
                with pytest.raises(errors.ForeignKeyViolation):
                    await conn.execute(
                        "INSERT INTO chunks (id,document_id,chunk_index,content,index_version) "
                        "VALUES (%s,%s,0,'x',1)",
                        (uuid4(), uuid4()),
                    )
                with pytest.raises(errors.CheckViolation):
                    await conn.execute(
                        "UPDATE documents SET status = 'unknown' WHERE id = %s", (doc_id,)
                    )
                with pytest.raises(errors.CheckViolation):
                    await conn.execute(
                        "UPDATE knowledge_bases SET embedding_identity = '[]' WHERE id = %s",
                        (ids[0],),
                    )
            assert (await c.post(doc_url + "/index")).status_code == 200
            async with pool.connection() as conn:
                assert await service.repo.chunks(conn, doc_id) == chunks
            assert (await c.delete(doc_url)).status_code == 204
            assert (await c.delete(doc_url)).status_code == 204
            assert (await c.get(doc_url)).json()["status"] == "deleted"
            assert (await c.post(url + "/search", json={"query": "服务"})).json()["results"] == []


async def test_partial_index_retry_delete_failure_and_recovery():
    async with knowledge() as (service, pool, model, ids):
        kb_id = await service.create("failure-test", owner_id=TEST_OWNER)
        ids.append(kb_id)
        real = service.vectors

        class FaultVectors(VectorRepo):
            fail_upsert = True
            fail_delete = True

            async def upsert(self, kb, chunks, vectors):
                await super().upsert(kb, chunks[:1], vectors[:1])
                if self.fail_upsert:
                    raise MilvusException(message="secret internal failure")
                await super().upsert(kb, chunks, vectors)

            async def delete(self, kb, id):
                if self.fail_delete:
                    raise MilvusException(message="secret delete failure")
                await super().delete(kb, id)

        fault = FaultVectors(real.client)
        service.vectors = fault
        with pytest.raises(KnowledgeError) as failed:
            await service.import_document(kb_id, "t", "服务内容" * 600, "s", owner_id=TEST_OWNER)
        id = failed.value.document_id
        assert id and "secret" not in failed.value.message
        assert (await service.get(kb_id, id, owner_id=TEST_OWNER)).status == "failed"
        assert await service.search(kb_id, "服务", 5, owner_id=TEST_OWNER) == []
        async with pool.connection() as conn:
            chunks = await service.repo.chunks(conn, id)
        fault.fail_upsert = False
        assert (await service.retry(kb_id, id, owner_id=TEST_OWNER)).status == "ready"
        async with pool.connection() as conn:
            assert await service.repo.chunks(conn, id) == chunks
        kb = await service.base(kb_id, owner_id=TEST_OWNER)
        assert await fault.visible(kb, chunks)
        with pytest.raises(KnowledgeError):
            await service.delete(kb_id, id, owner_id=TEST_OWNER)
        assert (await service.get(kb_id, id, owner_id=TEST_OWNER)).status == "delete_failed"
        assert await service.search(kb_id, "服务", 5, owner_id=TEST_OWNER) == []
        fault.fail_delete = False
        await service.delete(kb_id, id, owner_id=TEST_OWNER)
        # 遗留状态恢复和原文保留。
        await service.set_status(id, "indexing")
        await service.recover()
        assert (await service.get(kb_id, id, owner_id=TEST_OWNER)).status == "failed"
        await service.set_status(id, "deleting")
        await service.recover()
        assert (await service.get(kb_id, id, owner_id=TEST_OWNER)).status == "delete_failed"
        assert (await service.get(kb_id, id, owner_id=TEST_OWNER)).content
        # 身份与维度不兼容必须显式报错。
        service.identity = {"model": "changed"}
        with pytest.raises(KnowledgeError) as bad:
            await service.search(kb_id, "服务", 5, owner_id=TEST_OWNER)
        assert bad.value.code == "index_incompatible"


async def test_embedding_dimension_timeout_cancel_and_conflict():
    async with knowledge() as (service, pool, model, ids):
        kb_id = await service.create("timeout", owner_id=TEST_OWNER)
        ids.append(kb_id)
        model.dimension = 1
        with pytest.raises(KnowledgeError) as bad:
            await service.import_document(kb_id, "t", "服务", "s", owner_id=TEST_OWNER)
        id = bad.value.document_id
        assert bad.value.code == "embedding_invalid"
        assert (await service.get(kb_id, id, owner_id=TEST_OWNER)).status == "failed"
        model.dimension = 2
        model.gate = asyncio.Event()
        service.timeout = 0.05
        with pytest.raises(KnowledgeError) as timeout:
            await service.retry(kb_id, id, owner_id=TEST_OWNER)
        assert timeout.value.code == "execution_timeout"
        assert (await service.get(kb_id, id, owner_id=TEST_OWNER)).status == "failed"
        assert timeout.value.document_id == id
        assert (await service.get(kb_id, id, owner_id=TEST_OWNER)).error_code == "execution_timeout"
        service.timeout = 120
        task = asyncio.create_task(service.retry(kb_id, id, owner_id=TEST_OWNER))
        for _ in range(100):
            if (await service.get(kb_id, id, owner_id=TEST_OWNER)).status == "indexing":
                break
            await asyncio.sleep(0.01)
        with pytest.raises(KnowledgeError) as conflict:
            await service.delete(kb_id, id, owner_id=TEST_OWNER)
        assert conflict.value.code == "document_busy"
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert (await service.get(kb_id, id, owner_id=TEST_OWNER)).status == "failed"
        assert not service.busy
        model.gate.set()
        assert (await service.retry(kb_id, id, owner_id=TEST_OWNER)).status == "ready"


async def test_ready_commit_failure_and_pg_refill_validation():
    class FailingReadyRepo(KnowledgeRepo):
        async def status(self, conn, id, status, code=None, message=None):
            await super().status(conn, id, status, code, message)
            if status == "ready":
                await conn.execute("SELECT 1 / 0")

    async with knowledge() as (service, pool, model, ids):
        kb_id = await service.create("commit-failure", owner_id=TEST_OWNER)
        ids.append(kb_id)
        service.repo = FailingReadyRepo()
        with pytest.raises(KnowledgeError) as failed:
            await service.import_document(kb_id, "t", "服务原文", "s", owner_id=TEST_OWNER)
        id = failed.value.document_id
        assert (await service.get(kb_id, id, owner_id=TEST_OWNER)).status == "failed"
        assert await service.search(kb_id, "服务", 5, owner_id=TEST_OWNER) == []
        service.repo = KnowledgeRepo()
        await service.retry(kb_id, id, owner_id=TEST_OWNER)
        kb = await service.base(kb_id, owner_id=TEST_OWNER)
        async with pool.connection() as conn:
            chunks = await service.repo.chunks(conn, id)
        # Milvus 中的正文/来源不作为响应来源；PG 版本不符时丢弃命中。
        async with pool.connection() as conn:
            await conn.execute("UPDATE documents SET index_version = 2 WHERE id = %s", (id,))
        assert await service.search(kb_id, "服务", 5, owner_id=TEST_OWNER) == []
        async with pool.connection() as conn:
            await conn.execute("UPDATE documents SET index_version = 1 WHERE id = %s", (id,))
        result = await service.search(kb_id, "服务", 5, owner_id=TEST_OWNER)
        assert result[0].content == chunks[0].content
        # 模拟范围字段错误的派生向量；PG 回查仍阻止越界。
        other_id = await service.create("other", owner_id=TEST_OWNER)
        ids.append(other_id)
        foreign = await service.import_document(
            other_id, "foreign", "服务外部原文", "other", owner_id=TEST_OWNER
        )
        async with pool.connection() as conn:
            foreign_chunks = await service.repo.chunks(conn, foreign.id)
        await service.vectors.upsert(kb, foreign_chunks, [[1.0, 0.2]])
        assert all(
            row.document_id == id
            for row in await service.search(kb_id, "服务", 20, owner_id=TEST_OWNER)
        )

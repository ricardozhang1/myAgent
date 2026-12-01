"""仅对显式指定的隔离测试存储运行，不能指向业务库。"""

import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.base import empty_checkpoint
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from pymilvus import AsyncMilvusClient

from app.core.config import Settings
from app.main import create_app

pytestmark = pytest.mark.integration


def storage_settings():
    pg = os.environ.get("MYAGENT_TEST_DATABASE_URL")
    milvus = os.environ.get("MYAGENT_TEST_MILVUS_URI")
    if not pg or not milvus:
        pytest.skip("需要显式设置隔离测试存储 MYAGENT_TEST_DATABASE_URL / MYAGENT_TEST_MILVUS_URI")
    return Settings(_env_file=None, database_url=pg, milvus_uri=milvus, storage_timeout_seconds=5)


async def test_official_checkpoint_initialization_and_roundtrip():
    settings = storage_settings()
    config = {"configurable": {"thread_id": f"m1-test-{uuid4()}", "checkpoint_ns": ""}}
    checkpoint = empty_checkpoint()
    checkpoint["channel_values"] = {"messages": ["test-only"]}
    checkpoint["channel_versions"] = {"messages": "1"}
    async with AsyncPostgresSaver.from_conn_string(str(settings.database_url)) as saver:
        await saver.setup()
        await saver.setup()  # 官方 setup 可重复执行。
        saved_config = await saver.aput(
            config, checkpoint, {"source": "input", "step": 0}, checkpoint["channel_versions"]
        )
    async with AsyncPostgresSaver.from_conn_string(str(settings.database_url)) as saver:
        try:
            saved = await saver.aget_tuple(saved_config)
            assert saved.checkpoint["channel_values"] == {"messages": ["test-only"]}
        finally:
            await saver.adelete_thread(config["configurable"]["thread_id"])


def test_http_readiness_with_real_stores():
    with TestClient(create_app(storage_settings())) as client:
        response = client.get("/health/ready")
        assert response.status_code == 200, response.text
        assert set(response.json()["checks"].values()) == {"ok"}


async def test_milvus_filter_visibility_and_cleanup():
    settings = storage_settings()
    client = AsyncMilvusClient(uri=str(settings.milvus_uri), timeout=10)
    name = f"myagent_m1_{uuid4().hex}"
    created = False
    try:
        await client.create_collection(
            collection_name=name, dimension=2, metric_type="COSINE", consistency_level="Strong"
        )
        created = True
        await client.insert(
            collection_name=name,
            data=[
                {"id": 1, "vector": [1.0, 0.0], "knowledge_base_id": "allowed"},
                {"id": 2, "vector": [0.0, 1.0], "knowledge_base_id": "other"},
            ],
        )
        result = await client.search(
            collection_name=name,
            data=[[1.0, 0.0]],
            limit=5,
            filter='knowledge_base_id == "allowed"',
            output_fields=["knowledge_base_id"],
            consistency_level="Strong",
        )
        assert [hit["id"] for hit in result[0]] == [1]
        await client.delete(collection_name=name, ids=[1])
        assert (
            await client.query(collection_name=name, filter="id == 1", consistency_level="Strong")
            == []
        )
    finally:
        if created:
            await client.drop_collection(collection_name=name)
        await client.close()

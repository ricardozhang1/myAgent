"""原生异步 Milvus；只构造服务端可信 ID 的过滤表达式。"""

import json
from uuid import UUID

from pymilvus import AsyncMilvusClient, DataType, MilvusException

from app.models.knowledge import Chunk, KnowledgeBase


class VectorRepo:
    def __init__(self, client: AsyncMilvusClient) -> None:
        self.client = client

    async def ensure(self, kb: KnowledgeBase) -> None:
        name = kb.index_config["collection"]
        if await self.client.has_collection(collection_name=name):
            return
        schema = self.client.create_schema(auto_id=False, enable_dynamic_field=False)
        schema.add_field("id", DataType.VARCHAR, is_primary=True, max_length=36)
        schema.add_field("vector", DataType.FLOAT_VECTOR, dim=kb.embedding_dimension)
        schema.add_field("knowledge_base_id", DataType.VARCHAR, max_length=36)
        schema.add_field("document_id", DataType.VARCHAR, max_length=36)
        schema.add_field("index_version", DataType.INT64)
        indexes = self.client.prepare_index_params()
        indexes.add_index(field_name="vector", index_type="FLAT", metric_type="COSINE")
        await self.client.create_collection(
            collection_name=name, schema=schema, index_params=indexes, consistency_level="Strong"
        )

    async def upsert(
        self, kb: KnowledgeBase, chunks: list[Chunk], vectors: list[list[float]]
    ) -> None:
        await self.client.upsert(
            collection_name=kb.index_config["collection"],
            data=[
                {
                    "id": str(c.id),
                    "vector": v,
                    "knowledge_base_id": str(kb.id),
                    "document_id": str(c.document_id),
                    "index_version": c.index_version,
                }
                for c, v in zip(chunks, vectors, strict=True)
            ],
        )

    async def visible(self, kb: KnowledgeBase, chunks: list[Chunk]) -> bool:
        ids = [str(c.id) for c in chunks]
        rows = await self.client.query(
            collection_name=kb.index_config["collection"],
            filter=f"id in {json.dumps(ids)}",
            output_fields=["id"],
            consistency_level="Strong",
        )
        return {row["id"] for row in rows} == set(ids)

    async def search(self, kb: KnowledgeBase, vector: list[float], top_k: int) -> list[dict]:
        rows = await self.client.search(
            collection_name=kb.index_config["collection"],
            data=[vector],
            limit=top_k,
            filter=f'knowledge_base_id == "{kb.id}" and index_version == {kb.index_version}',
            search_params={"metric_type": "COSINE"},
            consistency_level="Strong",
        )
        return rows[0]

    async def delete(self, kb: KnowledgeBase, document_id: UUID) -> None:
        name = kb.index_config["collection"]
        # 索引创建之前失败的文档也可以删除；存储错误仍向上传播。
        if not await self.client.has_collection(collection_name=name):
            return
        expression = f'knowledge_base_id == "{kb.id}" and document_id == "{document_id}"'
        await self.client.delete(collection_name=name, filter=expression)
        remaining = await self.client.query(
            collection_name=name,
            filter=expression,
            output_fields=["id"],
            limit=1,
            consistency_level="Strong",
        )
        if remaining:
            raise MilvusException(message="向量删除尚未可见")

    async def drop(self, kb: KnowledgeBase) -> None:
        name = kb.index_config["collection"]
        if await self.client.has_collection(collection_name=name):
            await self.client.drop_collection(collection_name=name)
        if await self.client.has_collection(collection_name=name):
            raise MilvusException(message="知识库向量清理未完成")

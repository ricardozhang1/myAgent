"""知识用例、状态转换及 PostgreSQL/Milvus 协调。"""

import asyncio
import logging
import math
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from uuid import UUID, uuid4

import anyio
from langchain_core.embeddings import Embeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter
from openai import APIError
from psycopg import AsyncConnection
from psycopg import Error as PostgresError
from psycopg_pool import PoolTimeout
from pymilvus import MilvusException

from app.models.knowledge import Chunk, Document, KnowledgeBase, SearchResult
from app.repos.knowledge_repo import KnowledgeRepo
from app.repos.vector_repo import VectorRepo
from app.services.knowledge_parser import FileParseError, extract_text

logger = logging.getLogger(__name__)
CHUNKING = {"splitter": "RecursiveCharacterTextSplitter", "chunk_size": 800, "chunk_overlap": 120}


class KnowledgeError(Exception):
    def __init__(self, code: str, message: str, document_id: UUID | None = None) -> None:
        self.code = code
        self.message = message
        self.document_id = document_id
        super().__init__(message)


def convert_error(error: Exception, id: UUID | None = None) -> KnowledgeError:
    if isinstance(error, KnowledgeError):
        return KnowledgeError(error.code, error.message, id or error.document_id)
    if isinstance(error, TimeoutError):
        return KnowledgeError("execution_timeout", "知识操作超过时限。", id)
    if isinstance(error, APIError):
        return KnowledgeError("embedding_failed", "Embedding 服务请求失败。", id)
    if isinstance(error, (PostgresError, PoolTimeout, MilvusException)):
        logger.warning("Knowledge storage failed (%s)", type(error).__name__)
        return KnowledgeError("storage_unavailable", "知识存储操作失败。", id)
    logger.error("Knowledge operation failed (%s)", type(error).__name__)
    return KnowledgeError("internal_error", "知识操作失败。", id)


class KnowledgeService:
    def __init__(
        self,
        connections: Callable[[], AbstractAsyncContextManager[AsyncConnection]] | None,
        repo: KnowledgeRepo,
        vectors: VectorRepo | None,
        embeddings: Embeddings | None,
        identity: dict,
        dimension: int | None,
        *,
        timeout: float = 120,
    ) -> None:
        self.connections = connections
        self.repo = repo
        self.vectors = vectors
        self.embeddings = embeddings
        self.identity = identity
        self.dimension = dimension
        self.timeout = timeout
        self.busy: set[UUID] = set()
        self.creating_index = asyncio.Lock()
        self.base_users: dict[UUID, int] = {}
        self.deleting_bases: set[UUID] = set()

    @asynccontextmanager
    async def operation(
        self, id: UUID | None = None, *, expires_at: float | None = None
    ) -> AsyncIterator[asyncio.Timeout]:
        if self.connections is None:
            raise KnowledgeError("storage_unavailable", "请配置并迁移 PostgreSQL。")
        try:
            end = (
                expires_at
                if expires_at is not None
                else asyncio.get_running_loop().time() + self.timeout
            )
            async with asyncio.timeout_at(end) as deadline:
                yield deadline
        except Exception as error:
            raise convert_error(error, id if isinstance(error, TimeoutError) else None) from None

    def configured(self, kb: KnowledgeBase | None = None) -> None:
        if not self.embeddings or not self.vectors or not self.dimension:
            raise KnowledgeError("knowledge_not_configured", "请配置 Embedding 与 Milvus。")
        if self.dimension < 2:
            raise KnowledgeError("embedding_invalid", "Milvus 向量维度至少为 2。")
        if kb and (
            kb.embedding_identity != self.identity
            or kb.embedding_dimension != self.dimension
            or kb.chunking_config != CHUNKING
            or kb.index_version != 1
        ):
            raise KnowledgeError("index_incompatible", "知识库索引配置不匹配，需要显式重建。")

    async def base(
        self, kb_id: UUID, *, owner_id: UUID, include_inactive: bool = False
    ) -> KnowledgeBase:
        async with self.connections() as conn:
            kb = await self.repo.base(conn, kb_id)
        if kb is None or kb.owner_id is None or kb.owner_id != owner_id:
            raise KnowledgeError("knowledge_base_not_found", "知识库不存在。")
        if kb.status == "deleted" and not include_inactive:
            raise KnowledgeError("knowledge_base_not_found", "知识库不存在。")
        if kb.status != "active" and not include_inactive:
            raise KnowledgeError("knowledge_base_busy", "知识库正在删除或等待重试清理。")
        return kb

    async def create(self, name: str, *, owner_id: UUID) -> UUID:
        async with self.operation():
            self.configured()
            id = uuid4()
            kb = KnowledgeBase(
                id,
                name,
                self.identity,
                self.dimension,
                CHUNKING,
                {
                    "collection": f"myagent_kb_{id.hex}",
                    "metric": "COSINE",
                    "index_type": "FLAT",
                    "consistency": "Strong",
                },
                owner_id=owner_id,
            )
            async with self.connections() as conn, conn.transaction():
                await self.repo.create_base(conn, kb)
            return id

    async def get(self, kb_id: UUID, id: UUID, *, owner_id: UUID) -> Document:
        async with self.operation():
            await self.base(kb_id, owner_id=owner_id)
            async with self.connections() as conn:
                doc = await self.repo.document(conn, kb_id, id)
            if doc is None:
                raise KnowledgeError("document_not_found", "文档不存在。")
            return doc

    @asynccontextmanager
    async def exclusive(self, id: UUID) -> AsyncIterator[None]:
        if id in self.busy:
            raise KnowledgeError("document_busy", "文档正在索引或删除。", id)
        self.busy.add(id)
        try:
            yield
        finally:
            self.busy.discard(id)

    async def set_status(self, id: UUID, status: str, error: KnowledgeError | None = None) -> None:
        async with self.connections() as conn, conn.transaction():
            await self.repo.status(
                conn, id, status, error.code if error else None, error.message if error else None
            )

    async def failed(self, id: UUID, status: str, error: KnowledgeError) -> None:
        # 请求取消也必须清理；PG 不可用时保留活动状态，供启动恢复处理。
        with anyio.move_on_after(5, shield=True):
            try:
                await self.set_status(id, status, error)
            except (PostgresError, PoolTimeout) as failure:
                logger.warning("Knowledge cleanup failed (%s)", type(failure).__name__)

    async def import_document(
        self,
        kb_id: UUID,
        title: str,
        content: str,
        source: str,
        *,
        owner_id: UUID,
        document_id: UUID | None = None,
        expires_at: float | None = None,
    ) -> Document:
        id = document_id or uuid4()
        async with (
            self.operation(id, expires_at=expires_at) as deadline,
            self.access((kb_id,), owner_id=owner_id),
            self.exclusive(id),
        ):
            kb = await self.base(kb_id, owner_id=owner_id)
            self.configured(kb)
            if document_id is not None:
                async with self.connections() as conn:
                    existing = await self.repo.document(conn, kb_id, id)
                if existing is not None:
                    if (existing.title, existing.content, existing.source) != (
                        title,
                        content,
                        source,
                    ):
                        raise KnowledgeError("document_busy", "入库标识已绑定其他内容。", id)
                    if existing.status == "ready":
                        return existing
                    raise KnowledgeError(
                        "document_busy", "审批入库记录已存在，请查询并显式重试索引。", id
                    )
            splitter = RecursiveCharacterTextSplitter(
                chunk_size=CHUNKING["chunk_size"], chunk_overlap=CHUNKING["chunk_overlap"]
            )
            texts = await asyncio.to_thread(splitter.split_text, content)
            chunks = [Chunk(uuid4(), id, i, text, kb.index_version) for i, text in enumerate(texts)]
            doc = Document(id, kb_id, title, source, content, "indexing", kb.index_version)
            try:
                with anyio.CancelScope(shield=True):
                    async with self.connections() as conn, conn.transaction():
                        await self.repo.create_document(conn, doc, chunks)
                await self.index(kb, doc, chunks)
                return await self.get(kb_id, id, owner_id=owner_id)
            except BaseException as error:
                converted = (
                    convert_error(error, id)
                    if isinstance(error, Exception)
                    else KnowledgeError(
                        "execution_timeout" if deadline.expired() else "execution_cancelled",
                        "知识操作超过时限。" if deadline.expired() else "知识操作已取消。",
                        id,
                    )
                )
                await self.failed(id, "failed", converted)
                if isinstance(error, Exception):
                    raise converted from None
                raise

    async def import_approved(
        self,
        kb_id: UUID,
        title: str,
        content: str,
        source: str,
        *,
        owner_id: UUID,
        scope: tuple[UUID, ...],
        document_id: UUID,
    ) -> Document:
        self.check_scope(kb_id, scope)
        return await self.import_document(
            kb_id, title, content, source, owner_id=owner_id, document_id=document_id
        )

    async def import_upload(
        self,
        kb_id: UUID,
        title: str,
        data: bytes,
        filename: str,
        source: str | None,
        *,
        owner_id: UUID,
    ) -> Document:
        async with self.operation() as deadline, self.access((kb_id,), owner_id=owner_id):
            self.configured(await self.base(kb_id, owner_id=owner_id))
            try:
                content = await asyncio.to_thread(extract_text, data, filename)
            except FileParseError as error:
                raise KnowledgeError(error.code, error.message) from None
            # 将同一期限交给入库阶段，由其记录超时失败和可查询的 document_id。
            expires_at = deadline.when()
            deadline.reschedule(None)
            return await self.import_document(
                kb_id,
                title,
                content,
                filename if source is None else source,
                owner_id=owner_id,
                expires_at=expires_at,
            )

    def validate_vectors(self, vectors: list[list[float]], count: int, dimension: int) -> None:
        if len(vectors) != count or any(
            len(v) != dimension
            or not all(math.isfinite(x) for x in v)
            or not any(x != 0 for x in v)
            for v in vectors
        ):
            raise KnowledgeError("embedding_invalid", "Embedding 数量、维度或数值无效。")

    async def index(self, kb: KnowledgeBase, doc: Document, chunks: list[Chunk]) -> None:
        if (
            not chunks
            or doc.index_version != kb.index_version
            or any(c.index_version != kb.index_version for c in chunks)
        ):
            raise KnowledgeError("index_incompatible", "文档分块或索引版本无效。", doc.id)
        vectors = await self.embeddings.aembed_documents([c.content for c in chunks])
        self.validate_vectors(vectors, len(chunks), kb.embedding_dimension)
        async with self.creating_index:
            await self.vectors.ensure(kb)
        await self.vectors.upsert(kb, chunks, vectors)
        if not await self.vectors.visible(kb, chunks):
            raise KnowledgeError("storage_unavailable", "向量写入尚未可见。", doc.id)
        await self.set_status(doc.id, "ready")

    async def retry(self, kb_id: UUID, id: UUID, *, owner_id: UUID) -> Document:
        async with self.operation(id) as deadline, self.access((kb_id,), owner_id=owner_id):
            await self.get(kb_id, id, owner_id=owner_id)
            async with self.exclusive(id):
                doc = await self.get(kb_id, id, owner_id=owner_id)
                if doc.status == "ready":
                    return doc
                if doc.status != "failed":
                    raise KnowledgeError("document_busy", "当前文档状态不允许索引。", id)
                kb = await self.base(kb_id, owner_id=owner_id)
                self.configured(kb)
                async with self.connections() as conn:
                    chunks = await self.repo.chunks(conn, id)
                try:
                    await self.set_status(id, "indexing")
                    await self.index(kb, doc, chunks)
                    return await self.get(kb_id, id, owner_id=owner_id)
                except BaseException as error:
                    converted = (
                        convert_error(error, id)
                        if isinstance(error, Exception)
                        else KnowledgeError(
                            "execution_timeout" if deadline.expired() else "execution_cancelled",
                            "知识操作超过时限。" if deadline.expired() else "知识操作已取消。",
                            id,
                        )
                    )
                    await self.failed(id, "failed", converted)
                    if isinstance(error, Exception):
                        raise converted from None
                    raise

    async def delete(self, kb_id: UUID, id: UUID, *, owner_id: UUID) -> None:
        async with self.operation(id), self.access((kb_id,), owner_id=owner_id):
            await self.get(kb_id, id, owner_id=owner_id)
            async with self.exclusive(id):
                doc = await self.get(kb_id, id, owner_id=owner_id)
                if doc.status == "deleted":
                    return
                if doc.status in {"indexing", "deleting"}:
                    raise KnowledgeError("document_busy", "文档正在索引或删除。", id)
                kb = await self.base(kb_id, owner_id=owner_id)
                if self.vectors is None:
                    raise KnowledgeError("knowledge_not_configured", "请配置 Milvus。", id)
                try:
                    await self.set_status(id, "deleting")
                    await self.vectors.delete(kb, id)
                    await self.set_status(id, "deleted")
                except BaseException as error:
                    converted = KnowledgeError("storage_unavailable", "文档向量清理未完成。", id)
                    await self.failed(id, "delete_failed", converted)
                    if isinstance(error, Exception):
                        raise converted from None
                    raise

    async def search(
        self,
        kb_id: UUID,
        query: str,
        top_k: int,
        scope: tuple[UUID, ...] | None = None,
        *,
        owner_id: UUID,
    ) -> list[SearchResult]:
        self.check_scope(kb_id, scope)
        async with self.operation(), self.access((kb_id,), owner_id=owner_id):
            kb = await self.base(kb_id, owner_id=owner_id)
            self.configured(kb)
            vector = await self.embeddings.aembed_query(query)
            self.validate_vectors([vector], 1, kb.embedding_dimension)
            # 没有导入记录时 collection 尚未创建；仍须区分存储异常与空结果。
            async with self.creating_index:
                await self.vectors.ensure(kb)
            hits = await self.vectors.search(kb, vector, top_k)
            scores = {UUID(hit["id"]): float(hit["distance"]) for hit in hits}
            async with self.connections() as conn:
                rows = await self.repo.fill(conn, kb_id, list(scores), kb.index_version)
            by_id = {row["chunk_id"]: row for row in rows}
            return [
                SearchResult(**by_id[id], score=score)
                for id, score in scores.items()
                if id in by_id
            ]

    def check_scope(self, kb_id: UUID, scope: tuple[UUID, ...] | None) -> None:
        if scope is not None and kb_id not in scope:
            raise KnowledgeError("knowledge_base_not_found", "知识库不存在或不在会话范围内。")

    async def validate_scope(
        self, ids: tuple[UUID, ...], *, owner_id: UUID
    ) -> tuple[tuple[str, str], ...]:
        async with self.operation():
            bases = []
            for id in ids:
                kb = await self.base(id, owner_id=owner_id)
                self.configured(kb)
                bases.append((str(kb.id), kb.name))
            return tuple(bases)

    async def read_document(
        self,
        kb_id: UUID,
        document_id: UUID,
        chunk_id: UUID,
        scope: tuple[UUID, ...] | None = None,
        *,
        owner_id: UUID,
    ) -> list[SearchResult]:
        """读取锚点及前后各一个片段；可见性与直接搜索相同。"""
        self.check_scope(kb_id, scope)
        async with self.operation(), self.access((kb_id,), owner_id=owner_id):
            kb = await self.base(kb_id, owner_id=owner_id)
            self.configured(kb)
            async with self.connections() as conn:
                rows = await self.repo.read_chunks(
                    conn, kb_id, document_id, chunk_id, kb.index_version
                )
            if not rows:
                raise KnowledgeError("document_not_found", "文档或片段不可用。")
            return [SearchResult(**row, score=0.0) for row in rows]

    async def recover(self) -> None:
        async with self.connections() as conn, conn.transaction():
            for row in await self.repo.interrupted(conn):
                await self.repo.status(
                    conn,
                    row["id"],
                    "failed" if row["status"] == "indexing" else "delete_failed",
                    "execution_interrupted",
                    "上次知识操作中断，请显式重试。",
                )

    @asynccontextmanager
    async def access(self, ids: tuple[UUID, ...], *, owner_id: UUID) -> AsyncIterator[None]:
        acquired = []
        try:
            for id in dict.fromkeys(ids):
                await self.base(id, owner_id=owner_id)
                if id in self.deleting_bases:
                    raise KnowledgeError("knowledge_base_busy", "知识库正在删除。")
                self.base_users[id] = self.base_users.get(id, 0) + 1
                acquired.append(id)
            yield
        finally:
            for id in acquired:
                self.base_users[id] -= 1
                if not self.base_users[id]:
                    del self.base_users[id]

    async def list_bases(
        self, query: str, limit: int, offset: int, *, owner_id: UUID
    ) -> list[KnowledgeBase]:
        async with self.operation():
            async with self.connections() as conn:
                return await self.repo.list_bases(conn, owner_id, query, limit, offset)

    async def list_documents(
        self,
        kb_id: UUID,
        query: str,
        status: str | None,
        limit: int,
        offset: int,
        *,
        owner_id: UUID,
    ) -> list[Document]:
        async with self.operation():
            await self.base(kb_id, owner_id=owner_id)
            async with self.connections() as conn:
                return await self.repo.list_documents(conn, kb_id, query, status, limit, offset)

    async def rename(self, kb_id: UUID, name: str, *, owner_id: UUID) -> KnowledgeBase:
        async with self.operation(), self.access((kb_id,), owner_id=owner_id):
            async with self.connections() as conn, conn.transaction():
                await self.repo.rename_base(conn, kb_id, name)
            return await self.base(kb_id, owner_id=owner_id)

    async def edit(
        self, kb_id: UUID, id: UUID, title: str, source: str, *, owner_id: UUID
    ) -> Document:
        async with self.operation(), self.access((kb_id,), owner_id=owner_id):
            await self.get(kb_id, id, owner_id=owner_id)
            async with self.exclusive(id):
                doc = await self.get(kb_id, id, owner_id=owner_id)
                if doc.status not in {"ready", "failed"}:
                    raise KnowledgeError("document_busy", "当前状态不允许编辑文档。", id)
                async with self.connections() as conn, conn.transaction():
                    await self.repo.edit_document(conn, id, title, source)
                return await self.get(kb_id, id, owner_id=owner_id)

    async def delete_base(self, kb_id: UUID, *, owner_id: UUID) -> None:
        async with self.operation():
            kb = await self.base(kb_id, owner_id=owner_id, include_inactive=True)
            if kb.status == "deleted":
                return
            if self.base_users.get(kb_id) or kb_id in self.deleting_bases:
                raise KnowledgeError("knowledge_base_busy", "知识库有在途操作。")
            self.deleting_bases.add(kb_id)
            try:
                async with self.connections() as conn, conn.transaction():
                    if await self.repo.referencing_sessions(conn, kb_id):
                        raise KnowledgeError(
                            "knowledge_base_in_use", "请先删除引用该知识库的会话。"
                        )
                    if self.vectors is None:
                        raise KnowledgeError("knowledge_not_configured", "请配置 Milvus。")
                    await self.repo.base_status(conn, kb_id, "deleting")
                    await self.repo.delete_documents(conn, kb_id)
                try:
                    await self.vectors.drop(kb)
                    async with self.connections() as conn, conn.transaction():
                        await self.repo.base_status(conn, kb_id, "deleted")
                except BaseException:
                    with anyio.move_on_after(5, shield=True):
                        try:
                            async with self.connections() as conn, conn.transaction():
                                await self.repo.base_status(conn, kb_id, "delete_failed")
                        except (PostgresError, PoolTimeout):
                            logger.warning("Knowledge base deletion cleanup unavailable")
                    raise
            finally:
                self.deleting_bases.discard(kb_id)

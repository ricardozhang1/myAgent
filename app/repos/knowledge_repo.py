"""知识 PostgreSQL 操作；事务由 Service 提供。"""

from uuid import UUID

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.models.knowledge import Chunk, Document, KnowledgeBase

KB_FIELDS = (
    "id, name, embedding_identity, embedding_dimension, "
    "chunking_config, index_config, index_version, owner_id"
)
DOC_FIELDS = (
    "id, knowledge_base_id, title, source, content, status, index_version, "
    "error_code, error_message"
)


class KnowledgeRepo:
    async def create_base(self, conn: AsyncConnection, kb: KnowledgeBase) -> None:
        await conn.execute(
            f"INSERT INTO knowledge_bases ({KB_FIELDS}) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                kb.id,
                kb.name,
                Jsonb(kb.embedding_identity),
                kb.embedding_dimension,
                Jsonb(kb.chunking_config),
                Jsonb(kb.index_config),
                kb.index_version,
                kb.owner_id,
            ),
        )

    async def base(self, conn: AsyncConnection, id: UUID) -> KnowledgeBase | None:
        cur = await conn.execute(f"SELECT {KB_FIELDS} FROM knowledge_bases WHERE id = %s", (id,))
        row = await cur.fetchone()
        return KnowledgeBase(**row) if row else None

    async def create_document(
        self, conn: AsyncConnection, doc: Document, chunks: list[Chunk]
    ) -> None:
        await conn.execute(
            "INSERT INTO documents (id, knowledge_base_id, title, source, content, status, "
            "index_version) VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (
                doc.id,
                doc.knowledge_base_id,
                doc.title,
                doc.source,
                doc.content,
                doc.status,
                doc.index_version,
            ),
        )
        async with conn.cursor() as cur:
            await cur.executemany(
                "INSERT INTO chunks (id, document_id, chunk_index, content, index_version) "
                "VALUES (%s,%s,%s,%s,%s)",
                [(c.id, c.document_id, c.chunk_index, c.content, c.index_version) for c in chunks],
            )

    async def document(self, conn: AsyncConnection, kb_id: UUID, id: UUID) -> Document | None:
        cur = await conn.execute(
            f"SELECT {DOC_FIELDS} FROM documents WHERE knowledge_base_id = %s AND id = %s",
            (kb_id, id),
        )
        row = await cur.fetchone()
        return Document(**row) if row else None

    async def chunks(self, conn: AsyncConnection, id: UUID) -> list[Chunk]:
        cur = await conn.execute(
            "SELECT id, document_id, chunk_index, content, index_version FROM chunks "
            "WHERE document_id = %s ORDER BY chunk_index",
            (id,),
        )
        return [Chunk(**row) for row in await cur.fetchall()]

    async def status(
        self,
        conn: AsyncConnection,
        id: UUID,
        status: str,
        code: str | None = None,
        message: str | None = None,
    ) -> None:
        await conn.execute(
            "UPDATE documents SET status = %s, error_code = %s, error_message = %s, "
            "updated_at = now() WHERE id = %s",
            (status, code, message, id),
        )

    async def interrupted(self, conn: AsyncConnection) -> list[dict]:
        cur = await conn.execute(
            "SELECT id, status FROM documents WHERE status IN ('indexing','deleting')"
        )
        return await cur.fetchall()

    async def fill(
        self, conn: AsyncConnection, kb_id: UUID, ids: list[UUID], version: int
    ) -> list[dict]:
        cur = await conn.execute(
            "SELECT c.id AS chunk_id, d.id AS document_id, d.knowledge_base_id, "
            "c.content, d.title, d.source FROM chunks c JOIN documents d ON d.id = c.document_id "
            "WHERE c.id = ANY(%s) AND d.knowledge_base_id = %s AND d.status = 'ready' "
            "AND c.index_version = %s AND d.index_version = %s",
            (ids, kb_id, version, version),
        )
        return await cur.fetchall()

    async def read_chunks(
        self,
        conn: AsyncConnection,
        kb_id: UUID,
        document_id: UUID,
        chunk_id: UUID,
        version: int,
    ) -> list[dict]:
        cur = await conn.execute(
            "SELECT c.id AS chunk_id, d.id AS document_id, d.knowledge_base_id, "
            "c.content, d.title, d.source FROM chunks anchor "
            "JOIN documents d ON d.id = anchor.document_id "
            "JOIN chunks c ON c.document_id = d.id "
            "AND c.chunk_index BETWEEN anchor.chunk_index - 1 AND anchor.chunk_index + 1 "
            "WHERE anchor.id = %s AND d.id = %s AND d.knowledge_base_id = %s "
            "AND d.status = 'ready' AND d.index_version = %s "
            "AND anchor.index_version = %s AND c.index_version = %s ORDER BY c.chunk_index",
            (chunk_id, document_id, kb_id, version, version, version),
        )
        return await cur.fetchall()

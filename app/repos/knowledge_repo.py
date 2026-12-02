"""知识 PostgreSQL 操作；事务由 Service 提供。"""

from uuid import UUID

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.models.knowledge import Chunk, Document, KnowledgeBase

KB_FIELDS = (
    "id, name, embedding_identity, embedding_dimension, "
    "chunking_config, index_config, index_version, owner_id, status"
)
DOC_FIELDS = (
    "id, knowledge_base_id, title, source, content, status, index_version, "
    "error_code, error_message"
)


class KnowledgeRepo:
    async def create_base(self, conn: AsyncConnection, kb: KnowledgeBase) -> None:
        await conn.execute(
            f"INSERT INTO knowledge_bases ({KB_FIELDS}) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                kb.id,
                kb.name,
                Jsonb(kb.embedding_identity),
                kb.embedding_dimension,
                Jsonb(kb.chunking_config),
                Jsonb(kb.index_config),
                kb.index_version,
                kb.owner_id,
                kb.status,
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

    async def list_bases(
        self, conn: AsyncConnection, owner_id: UUID, query: str, limit: int, offset: int
    ) -> list[KnowledgeBase]:
        cur = await conn.execute(
            f"SELECT {KB_FIELDS} FROM knowledge_bases WHERE owner_id=%s AND status <> 'deleted' "
            "AND strpos(lower(name),lower(%s)) > 0 ORDER BY created_at DESC,id DESC "
            "LIMIT %s OFFSET %s",
            (owner_id, query, limit, offset),
        )
        return [KnowledgeBase(**row) for row in await cur.fetchall()]

    async def list_documents(
        self,
        conn: AsyncConnection,
        kb_id: UUID,
        query: str,
        status: str | None,
        limit: int,
        offset: int,
    ) -> list[Document]:
        cur = await conn.execute(
            f"SELECT {DOC_FIELDS} FROM documents WHERE knowledge_base_id=%s "
            "AND (%s::text IS NULL OR status=%s) AND (status <> 'deleted' OR %s='deleted') "
            "AND (strpos(lower(title),lower(%s)) > 0 OR strpos(lower(source),lower(%s)) > 0) "
            "ORDER BY created_at DESC,id DESC LIMIT %s OFFSET %s",
            (kb_id, status, status, status, query, query, limit, offset),
        )
        return [Document(**row) for row in await cur.fetchall()]

    async def rename_base(self, conn: AsyncConnection, id: UUID, name: str) -> None:
        await conn.execute(
            "UPDATE knowledge_bases SET name=%s,updated_at=now() WHERE id=%s", (name, id)
        )

    async def edit_document(self, conn: AsyncConnection, id: UUID, title: str, source: str) -> None:
        await conn.execute(
            "UPDATE documents SET title=%s,source=%s,updated_at=now() WHERE id=%s",
            (title, source, id),
        )

    async def base_status(self, conn: AsyncConnection, id: UUID, status: str) -> None:
        await conn.execute(
            "UPDATE knowledge_bases SET status=%s,updated_at=now() WHERE id=%s", (status, id)
        )

    async def referencing_sessions(self, conn: AsyncConnection, id: UUID) -> bool:
        cur = await conn.execute(
            "SELECT 1 FROM sessions WHERE %s=ANY(knowledge_base_ids) AND status <> "
            "'deleted' LIMIT 1",
            (id,),
        )
        return await cur.fetchone() is not None

    async def delete_documents(self, conn: AsyncConnection, id: UUID) -> None:
        await conn.execute(
            "UPDATE documents SET "
            "status='deleted',error_code=NULL,error_message=NULL,updated_at=now() "
            "WHERE knowledge_base_id=%s",
            (id,),
        )

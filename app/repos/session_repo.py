"""会话 SQL；连接和事务由 Service 传入，不在这里提交事务。"""

from uuid import UUID

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.models.session import PublicMessage, Session


class SessionRepo:
    async def create(
        self,
        connection: AsyncConnection,
        id: UUID,
        thread_id: str,
        knowledge_base_ids: tuple[UUID, ...] = (),
        *,
        owner_id: UUID,
    ) -> None:
        await connection.execute(
            "INSERT INTO sessions (id, thread_id, knowledge_base_ids, owner_id) "
            "VALUES (%s, %s, %s, %s)",
            (id, thread_id, list(knowledge_base_ids), owner_id),
        )

    async def get(self, connection: AsyncConnection, id: UUID) -> Session | None:
        cursor = await connection.execute(
            "SELECT id, thread_id, status, knowledge_base_ids, owner_id, name "
            "FROM sessions WHERE id = %s",
            (id,),
        )
        row = await cursor.fetchone()
        if row:
            row["knowledge_base_ids"] = tuple(row["knowledge_base_ids"])
            return Session(**row)
        return None

    async def stats(self, connection: AsyncConnection, id: UUID) -> dict:
        cursor = await connection.execute(
            "SELECT count(*) AS count, bool_or(status = 'running') AS running "
            "FROM turns WHERE session_id = %s",
            (id,),
        )
        return await cursor.fetchone()

    async def start(
        self, connection: AsyncConnection, id: UUID, session_id: UUID, turn_no: int, message: str
    ) -> None:
        await connection.execute(
            "INSERT INTO turns (id, session_id, turn_no, status, user_content) "
            "VALUES (%s, %s, %s, 'running', %s)",
            (id, session_id, turn_no, message),
        )

    async def complete(
        self,
        connection: AsyncConnection,
        id: UUID,
        answer: str,
        citations: list[dict],
    ) -> None:
        await connection.execute(
            "UPDATE turns SET status = 'completed', answer = %s, citations = %s, "
            "finished_at = now() WHERE id = %s",
            (answer, Jsonb(citations), id),
        )

    async def turn_status(self, connection: AsyncConnection, id: UUID, status: str) -> None:
        await connection.execute("UPDATE turns SET status=%s WHERE id=%s", (status, id))

    async def touch(self, connection: AsyncConnection, id: UUID, status: str) -> None:
        await connection.execute(
            "UPDATE sessions SET status = %s, updated_at = now() WHERE id = %s", (status, id)
        )

    async def fail(self, connection: AsyncConnection, session_id: UUID, code: str) -> None:
        await connection.execute(
            "UPDATE turns SET status = 'failed', error_code = %s, finished_at = now() "
            "WHERE session_id = %s AND status IN ('running','awaiting_approval')",
            (code, session_id),
        )

    async def running_sessions(self, connection: AsyncConnection) -> list[UUID]:
        cursor = await connection.execute(
            "SELECT DISTINCT session_id FROM turns WHERE status = 'running'"
        )
        return [row["session_id"] for row in await cursor.fetchall()]

    async def history(self, connection: AsyncConnection, id: UUID) -> list[PublicMessage]:
        cursor = await connection.execute(
            "SELECT user_content, answer, citations FROM turns "
            "WHERE session_id = %s AND status = 'completed' ORDER BY turn_no",
            (id,),
        )
        return [
            message
            for row in await cursor.fetchall()
            for message in (
                PublicMessage("user", row["user_content"]),
                PublicMessage("assistant", row["answer"], tuple(row["citations"])),
            )
        ]

    async def list_owned(
        self, connection: AsyncConnection, owner_id: UUID, query: str, limit: int, offset: int
    ) -> list[Session]:
        cur = await connection.execute(
            "SELECT id, thread_id, status, knowledge_base_ids, owner_id, name FROM sessions "
            "WHERE owner_id=%s AND status <> 'deleted' AND strpos(lower(name),lower(%s)) > 0 "
            "ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
            (owner_id, query, limit, offset),
        )
        rows = await cur.fetchall()
        return [
            Session(**{**row, "knowledge_base_ids": tuple(row["knowledge_base_ids"])})
            for row in rows
        ]

    async def rename(self, connection: AsyncConnection, id: UUID, name: str) -> None:
        await connection.execute(
            "UPDATE sessions SET name=%s, updated_at=now() WHERE id=%s", (name, id)
        )

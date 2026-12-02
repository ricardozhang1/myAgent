"""长期记忆 SQL；事务与业务权限由 Service 管理。"""

from uuid import UUID

from psycopg import AsyncConnection

from app.models.memory import Memory


class MemoryRepo:
    async def create(self, conn: AsyncConnection, id: UUID, owner: UUID, content: str) -> None:
        await conn.execute(
            "INSERT INTO memories (id,owner_id,content) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
            (id, owner, content),
        )

    async def get(self, conn: AsyncConnection, id: UUID, owner: UUID) -> Memory | None:
        row = await (
            await conn.execute(
                "SELECT id,content,created_at FROM memories WHERE id=%s AND owner_id=%s",
                (id, owner),
            )
        ).fetchone()
        return Memory(**row) if row else None

    async def list(
        self, conn: AsyncConnection, owner: UUID, query: str, limit: int, offset: int
    ) -> list[Memory]:
        rows = await (
            await conn.execute(
                "SELECT id,content,created_at FROM memories WHERE owner_id=%s "
                "AND strpos(lower(content),lower(%s)) > 0 "
                "ORDER BY created_at DESC,id DESC LIMIT %s OFFSET %s",
                (owner, query, limit, offset),
            )
        ).fetchall()
        return [Memory(**row) for row in rows]

    async def delete(self, conn: AsyncConnection, id: UUID, owner: UUID) -> bool:
        result = await conn.execute("DELETE FROM memories WHERE id=%s AND owner_id=%s", (id, owner))
        return result.rowcount == 1

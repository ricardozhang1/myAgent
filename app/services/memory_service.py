"""长期记忆用例、所有者边界及事务。"""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from uuid import UUID, uuid4

from psycopg import AsyncConnection
from psycopg import Error as PostgresError
from psycopg_pool import PoolTimeout

from app.models.memory import Memory, MemoryProposal
from app.repos.memory_repo import MemoryRepo


class MemoryError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code, self.message = code, message
        super().__init__(message)


class MemoryService:
    def __init__(
        self,
        connections: Callable[[], AbstractAsyncContextManager[AsyncConnection]] | None,
        repo: MemoryRepo,
    ) -> None:
        self.connections, self.repo = connections, repo

    def require_storage(self, owner_id: UUID) -> None:
        if owner_id is None:
            raise MemoryError("unauthenticated", "缺少可信身份。")
        if self.connections is None:
            raise MemoryError("storage_unavailable", "请配置记忆存储。")

    async def save(
        self, proposal: MemoryProposal, *, owner_id: UUID, memory_id: UUID | None = None
    ) -> Memory:
        self.require_storage(owner_id)
        id = memory_id or uuid4()
        try:
            async with self.connections() as conn, conn.transaction():
                await self.repo.create(conn, id, owner_id, proposal.content)
                result = await self.repo.get(conn, id, owner_id)
                if result is None or result.content != proposal.content:
                    raise MemoryError("memory_conflict", "记忆标识已被使用。")
                return result
        except (PostgresError, PoolTimeout):
            raise MemoryError("storage_unavailable", "记忆存储不可用。") from None

    async def get(self, id: UUID, *, owner_id: UUID) -> Memory:
        self.require_storage(owner_id)
        try:
            async with self.connections() as conn:
                result = await self.repo.get(conn, id, owner_id)
                if result is None:
                    raise MemoryError("memory_not_found", "记忆不存在。")
                return result
        except (PostgresError, PoolTimeout):
            raise MemoryError("storage_unavailable", "记忆存储不可用。") from None

    async def search(
        self, query: str = "", limit: int = 10, offset: int = 0, *, owner_id: UUID
    ) -> list[Memory]:
        self.require_storage(owner_id)
        try:
            async with self.connections() as conn:
                return await self.repo.list(conn, owner_id, query, limit, offset)
        except (PostgresError, PoolTimeout):
            raise MemoryError("storage_unavailable", "记忆存储不可用。") from None

    async def delete(self, id: UUID, *, owner_id: UUID) -> None:
        self.require_storage(owner_id)
        try:
            async with self.connections() as conn, conn.transaction():
                if not await self.repo.delete(conn, id, owner_id):
                    raise MemoryError("memory_not_found", "记忆不存在。")
        except (PostgresError, PoolTimeout):
            raise MemoryError("storage_unavailable", "记忆存储不可用。") from None

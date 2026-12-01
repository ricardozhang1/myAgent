"""只执行存储探测，不决定 HTTP 或业务就绪状态。"""

from psycopg_pool import AsyncConnectionPool
from pymilvus import AsyncMilvusClient


class CheckpointNotInitialized(Exception):
    """官方 checkpoint 表尚未初始化。"""


class HealthRepo:
    def __init__(
        self,
        pool: AsyncConnectionPool | None,
        milvus: AsyncMilvusClient | None,
        timeout: float,
    ) -> None:
        self.pool = pool
        self.milvus = milvus
        self.timeout = timeout

    async def check_postgres(self) -> None:
        assert self.pool is not None
        async with self.pool.connection(timeout=self.timeout) as connection:
            await connection.execute("SELECT 1")

    async def check_checkpoint(self) -> None:
        assert self.pool is not None
        async with self.pool.connection(timeout=self.timeout) as connection:
            cursor = await connection.execute(
                "SELECT to_regclass('checkpoints') IS NOT NULL "
                "AND to_regclass('checkpoint_blobs') IS NOT NULL "
                "AND to_regclass('checkpoint_writes') IS NOT NULL "
                "AND to_regclass('checkpoint_migrations') IS NOT NULL AS ready"
            )
            row = await cursor.fetchone()
            if not row or not row["ready"]:
                raise CheckpointNotInitialized("checkpoint schema is not initialized")

    async def check_milvus(self) -> None:
        assert self.milvus is not None
        await self.milvus.list_collections(timeout=self.timeout)

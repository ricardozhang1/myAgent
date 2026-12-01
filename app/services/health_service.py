"""汇总当前存储基线的就绪状态。"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Literal

from psycopg import Error as PostgresError
from psycopg_pool import PoolTimeout
from pymilvus import MilvusException

from app.models.health import Readiness
from app.repos.health_repo import CheckpointNotInitialized, HealthRepo

logger = logging.getLogger(__name__)


class HealthService:
    def __init__(self, repo: HealthRepo, timeout: float) -> None:
        self.repo = repo
        self.timeout = timeout

    async def readiness(self) -> Readiness:
        async def check(
            configured: bool, probe: Callable[[], Awaitable[None]]
        ) -> Literal["ok", "not_configured", "unavailable"]:
            if not configured:
                return "not_configured"
            try:
                async with asyncio.timeout(self.timeout):
                    await probe()
            except (
                PostgresError,
                PoolTimeout,
                MilvusException,
                TimeoutError,
                OSError,
                CheckpointNotInitialized,
            ) as error:
                # 不输出异常文本：第三方异常可能包含连接串或认证信息。
                logger.warning("Storage readiness failed (%s)", type(error).__name__)
                return "unavailable"
            return "ok"

        postgres, checkpoint, milvus = await asyncio.gather(
            check(self.repo.pool is not None, self.repo.check_postgres),
            check(self.repo.pool is not None, self.repo.check_checkpoint),
            check(self.repo.milvus is not None, self.repo.check_milvus),
        )
        checks = {"postgres": postgres, "checkpoint": checkpoint, "milvus": milvus}
        return Readiness(ready=all(value == "ok" for value in checks.values()), checks=checks)

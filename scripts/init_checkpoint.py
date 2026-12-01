"""独立运维入口：仅运行官方 checkpoint 初始化，不迁移业务表。"""

import asyncio

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from app.core.config import Settings


async def initialize() -> None:
    settings = Settings()
    if settings.database_url is None:
        raise SystemExit("请先设置 DATABASE_URL。")
    async with AsyncPostgresSaver.from_conn_string(str(settings.database_url)) as saver:
        await saver.setup()


if __name__ == "__main__":
    asyncio.run(initialize())

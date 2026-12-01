"""业务数据库迁移环境；checkpoint 表由 LangGraph 独立管理。"""

import os
from logging.config import fileConfig

from alembic import context
from alembic.util import CommandError
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# 当前没有 ORM metadata，迁移脚本显式编写 upgrade/downgrade。
target_metadata = None


def get_database_url() -> URL:
    """读取标准 PostgreSQL URL，交给 SQLAlchemy 的 psycopg 方言。"""
    value = os.environ.get("DATABASE_URL")
    if not value:
        raise CommandError("请设置 DATABASE_URL，格式为 postgresql://用户:密码@主机:端口/数据库。")
    try:
        url = make_url(value)
    except (ArgumentError, ValueError):
        raise CommandError("DATABASE_URL 格式无效，请使用标准 PostgreSQL URL。") from None
    if url.drivername != "postgresql":
        raise CommandError("DATABASE_URL 必须使用 postgresql:// 协议。")
    if not url.database:
        raise CommandError("DATABASE_URL 必须指定目标数据库名。")
    return url.set(drivername="postgresql+psycopg")


def run_migrations_offline() -> None:
    """生成 PostgreSQL SQL，不读取连接凭据或连接数据库。"""
    context.configure(
        dialect_name="postgresql",
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """在独立运维命令中同步迁移，不进入 HTTP 事件循环。"""
    engine = create_engine(
        get_database_url(),
        poolclass=pool.NullPool,
        connect_args={"connect_timeout": 10},
    )
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=target_metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

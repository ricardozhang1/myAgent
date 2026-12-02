"""连接生命周期与依赖装配；不在启动时执行数据库 DDL。"""

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from hashlib import sha256

from fastapi import FastAPI, Request
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import Error as PostgresError
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool, PoolTimeout
from pymilvus import AsyncMilvusClient

from app.agent.factory import build_agent
from app.agent.runtime import AgentRuntime
from app.agent.skills import create_skill_tools, discover_skills
from app.agent.tools.file_write import create_file_write_tool, create_sandbox_read_tool
from app.agent.tools.files import create_file_tools
from app.agent.tools.knowledge import create_knowledge_tools
from app.agent.tools.knowledge_write import create_knowledge_write_tool
from app.agent.tools.memory import create_memory_tools
from app.agent.tools.python_execution import create_python_tool
from app.agent.tools.research import create_research_tool
from app.agent.tools.shell_execution import create_shell_tool
from app.core.config import Settings
from app.core.model_clients import create_chat_model, create_embeddings
from app.repos.approval_repo import ApprovalRepo
from app.repos.file_repo import FileRepo
from app.repos.health_repo import HealthRepo
from app.repos.knowledge_repo import KnowledgeRepo
from app.repos.memory_repo import MemoryRepo
from app.repos.session_repo import SessionRepo
from app.repos.vector_repo import VectorRepo
from app.runners.python_runner import PythonRunner
from app.runners.shell_runner import ShellRunner
from app.services.auth_service import AuthService
from app.services.file_service import FileService
from app.services.health_service import HealthService
from app.services.knowledge_service import KnowledgeService
from app.services.memory_service import MemoryService
from app.services.python_service import PythonService
from app.services.session_service import SessionService
from app.services.shell_service import ShellService


def application_lifespan(
    settings: Settings,
) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        pool = None
        milvus = None
        try:
            app.state.auth_service = AuthService(settings.auth_tokens)
            skills = (
                await asyncio.to_thread(discover_skills, settings.runtime_skills_root)
                if settings.runtime_skills_root is not None
                else ()
            )
            if settings.database_url is not None:
                pool = AsyncConnectionPool(
                    str(settings.database_url),
                    open=False,
                    min_size=0,
                    max_size=4,
                    timeout=settings.storage_timeout_seconds,
                    kwargs={
                        "autocommit": True,
                        "prepare_threshold": 0,
                        "row_factory": dict_row,
                        "connect_timeout": max(1, int(settings.storage_timeout_seconds)),
                        "options": (
                            f"-c statement_timeout={int(settings.storage_timeout_seconds * 1000)}"
                        ),
                    },
                )
                await pool.open()
            if settings.milvus_uri is not None:
                milvus = AsyncMilvusClient(
                    uri=str(settings.milvus_uri),
                    token=settings.milvus_token.get_secret_value(),
                    db_name=settings.milvus_database,
                    timeout=settings.storage_timeout_seconds,
                )
            app.state.checkpointer = AsyncPostgresSaver(pool) if pool else None
            app.state.health_service = HealthService(
                HealthRepo(pool, milvus, settings.storage_timeout_seconds),
                settings.storage_timeout_seconds,
            )
            embedding_ready = all(
                (
                    settings.embedding_base_url,
                    settings.embedding_api_key,
                    settings.embedding_model,
                    settings.embedding_dimension,
                )
            )
            app.state.knowledge_service = KnowledgeService(
                pool.connection if pool else None,
                KnowledgeRepo(),
                VectorRepo(milvus) if milvus else None,
                create_embeddings(settings) if embedding_ready else None,
                {
                    "provider": "openai-compatible",
                    "endpoint_sha256": sha256(
                        str(settings.embedding_base_url).encode()
                    ).hexdigest(),
                    "model": settings.embedding_model,
                },
                settings.embedding_dimension,
            )
            app.state.memory_service = MemoryService(
                pool.connection if pool else None, MemoryRepo()
            )
            files = (
                FileService(FileRepo(settings.file_output_root))
                if settings.file_output_root
                else None
            )
            python = (
                PythonService(PythonRunner(settings.python_sandbox_image), files)
                if settings.python_sandbox_image
                else None
            )
            shell = (
                ShellService(ShellRunner(settings.shell_sandbox_image), files)
                if settings.shell_sandbox_image
                else None
            )
            agent = None
            if pool and all((settings.llm_base_url, settings.llm_api_key, settings.llm_model)):
                tools = (
                    create_file_tools(settings.workspace_root, settings.credential_directories)
                    if settings.workspace_root
                    else []
                )
                tools += create_knowledge_tools(
                    app.state.knowledge_service.search, app.state.knowledge_service.read_document
                )
                model = create_chat_model(settings)
                tools.append(create_research_tool(model, tools))
                tools += create_memory_tools(
                    app.state.memory_service.save, app.state.memory_service.search
                )
                tools += create_skill_tools(skills)
                if files:
                    tools.extend(
                        [create_file_write_tool(files.write), create_sandbox_read_tool(files.read)]
                    )
                if shell:
                    tools.append(create_shell_tool(shell.execute))
                if python:
                    tools.append(create_python_tool(python.execute))
                tools.append(
                    create_knowledge_write_tool(app.state.knowledge_service.import_approved)
                )
                agent = AgentRuntime(
                    build_agent(
                        model,
                        tools,
                        app.state.checkpointer,
                        skills=skills,
                        summary_trigger_tokens=settings.summary_trigger_tokens,
                        summary_keep_messages=settings.summary_keep_messages,
                    ),
                    {tool.name for tool in tools},
                )
            app.state.session_service = SessionService(
                pool.connection if pool else None,
                SessionRepo(),
                agent,
                knowledge=app.state.knowledge_service,
                approvals=ApprovalRepo(),
                files=files,
                python=python,
                shell=shell,
                memory=app.state.memory_service,
            )
            if pool:
                try:
                    await app.state.knowledge_service.recover()
                except (PostgresError, PoolTimeout) as error:
                    logging.getLogger(__name__).warning(
                        "Knowledge startup recovery unavailable (%s)", type(error).__name__
                    )
                try:
                    await app.state.session_service.recover()
                except (PostgresError, PoolTimeout) as error:
                    logging.getLogger(__name__).warning(
                        "Session startup recovery unavailable (%s)", type(error).__name__
                    )
            yield
        finally:
            try:
                if milvus is not None:
                    await milvus.close()
            finally:
                if pool is not None:
                    await pool.close()

    return lifespan


def get_health_service(request: Request) -> HealthService:
    return request.app.state.health_service


def get_auth_service(request: Request) -> AuthService:
    return request.app.state.auth_service


def get_session_service(request: Request) -> SessionService:
    return request.app.state.session_service


def get_knowledge_service(request: Request) -> KnowledgeService:
    return request.app.state.knowledge_service


def get_memory_service(request: Request) -> MemoryService:
    return request.app.state.memory_service

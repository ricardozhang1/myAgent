"""HTTP 应用工厂，仅组装生命周期与路由。"""

from fastapi import FastAPI

from app.core.config import Settings
from app.core.dependencies import application_lifespan
from app.routers.health_router import router
from app.routers.knowledge_router import router as knowledge_router
from app.routers.memory_router import router as memory_router
from app.routers.session_router import router as session_router


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings()
    app = FastAPI(title="myAgent", lifespan=application_lifespan(settings))
    app.include_router(router)
    app.include_router(session_router)
    app.include_router(knowledge_router)
    app.include_router(memory_router)
    return app

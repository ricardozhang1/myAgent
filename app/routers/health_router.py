"""无参数健康路由，无需空 Controller。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Response

from app.core.dependencies import get_health_service
from app.services.health_service import HealthService
from app.views.health_view import HealthResponse, ReadinessResponse, readiness_view

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    return HealthResponse()


@router.get(
    "/health/ready",
    response_model=ReadinessResponse,
    responses={503: {"model": ReadinessResponse, "description": "存储未配置或不可用"}},
)
async def readiness(
    response: Response,
    service: Annotated[HealthService, Depends(get_health_service)],
) -> ReadinessResponse:
    result = await service.readiness()
    response.status_code = 200 if result.ready else 503
    return readiness_view(result)

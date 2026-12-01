"""健康响应 schema 与纯转换。"""

from typing import Literal

from pydantic import BaseModel

from app.models.health import Readiness


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: dict[str, Literal["ok", "not_configured", "unavailable"]]


def readiness_view(result: Readiness) -> ReadinessResponse:
    return ReadinessResponse(status="ready" if result.ready else "not_ready", checks=result.checks)

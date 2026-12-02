"""记忆 HTTP 绑定与状态映射。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app.controllers.memory_controller import CreateMemoryRequest, MemoryQuery
from app.core.dependencies import get_memory_service
from app.models.memory import MemoryProposal
from app.routers.authentication import Caller
from app.services.memory_service import MemoryError, MemoryService
from app.views.memory_view import MemoryResponse

router = APIRouter(
    prefix="/api/v1/memories",
    tags=["memory"],
    responses={
        401: {"description": "需要有效 Bearer Token"},
        503: {"description": "认证或存储不可用"},
        404: {"description": "记忆不存在"},
    },
)
Service = Annotated[MemoryService, Depends(get_memory_service)]


def http_error(error: MemoryError) -> HTTPException:
    return HTTPException(
        {"memory_not_found": 404, "memory_conflict": 409}.get(error.code, 503),
        detail={"code": error.code, "message": error.message},
    )


@router.post("", status_code=201, response_model=MemoryResponse)
async def create(body: CreateMemoryRequest, service: Service, caller: Caller) -> MemoryResponse:
    try:
        return MemoryResponse.model_validate(
            await service.save(MemoryProposal(content=body.content), owner_id=caller)
        )
    except MemoryError as error:
        raise http_error(error) from None


@router.get("", response_model=list[MemoryResponse])
async def search(
    params: Annotated[MemoryQuery, Query()], service: Service, caller: Caller
) -> list[MemoryResponse]:
    try:
        return [
            MemoryResponse.model_validate(row)
            for row in await service.search(**params.model_dump(), owner_id=caller)
        ]
    except MemoryError as error:
        raise http_error(error) from None


@router.get("/{memory_id}", response_model=MemoryResponse)
async def get(memory_id: UUID, service: Service, caller: Caller) -> MemoryResponse:
    try:
        return MemoryResponse.model_validate(await service.get(memory_id, owner_id=caller))
    except MemoryError as error:
        raise http_error(error) from None


@router.delete("/{memory_id}", status_code=204)
async def delete(memory_id: UUID, service: Service, caller: Caller) -> Response:
    try:
        await service.delete(memory_id, owner_id=caller)
        return Response(status_code=204)
    except MemoryError as error:
        raise http_error(error) from None

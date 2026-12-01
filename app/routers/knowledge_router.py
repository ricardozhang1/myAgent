"""知识路由、请求体资源限制与 HTTP 错误映射。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.routing import APIRoute
from starlette.types import Receive, Scope, Send

from app.controllers.knowledge_controller import (
    CreateKnowledgeBaseRequest,
    ImportDocumentRequest,
    SearchRequest,
)
from app.core.dependencies import get_knowledge_service
from app.routers.authentication import Caller
from app.services.knowledge_service import KnowledgeError, KnowledgeService
from app.views.knowledge_view import (
    DocumentResponse,
    KnowledgeBaseResponse,
    SearchResponse,
    SearchResultResponse,
    document_view,
)


class BoundedKnowledgeRoute(APIRoute):
    async def handle(self, scope: Scope, receive: Receive, send: Send) -> None:
        size = 0

        async def bounded_receive() -> dict:
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > 1024 * 1024:
                raise HTTPException(
                    413, detail={"code": "payload_too_large", "message": "请求体超过 1 MiB。"}
                )
            return message

        await super().handle(scope, bounded_receive, send)


router = APIRouter(
    prefix="/api/v1/knowledge-bases",
    tags=["knowledge"],
    route_class=BoundedKnowledgeRoute,
    responses={
        401: {"description": "需要有效 Bearer Token"},
        503: {"description": "认证或业务依赖未配置/不可用"},
    },
)
Service = Annotated[KnowledgeService, Depends(get_knowledge_service)]


def http_error(error: KnowledgeError) -> HTTPException:
    code = error.code
    status = 503
    if code in {"knowledge_base_not_found", "document_not_found"}:
        status = 404
    elif code in {"document_busy", "index_incompatible"}:
        status = 409
    elif code in {"embedding_failed", "embedding_invalid"}:
        status = 502
    elif code == "internal_error":
        status = 500
    elif code == "execution_timeout":
        status = 504
    detail = {"code": code, "message": error.message}
    if error.document_id:
        detail["document_id"] = str(error.document_id)
    return HTTPException(status, detail=detail)


@router.post("", status_code=201, response_model=KnowledgeBaseResponse)
async def create_base(
    body: CreateKnowledgeBaseRequest, service: Service, caller: Caller
) -> KnowledgeBaseResponse:
    try:
        return KnowledgeBaseResponse(
            knowledge_base_id=await service.create(body.name, owner_id=caller)
        )
    except KnowledgeError as error:
        raise http_error(error) from None


@router.post("/{kb_id}/documents", status_code=201, response_model=DocumentResponse)
async def import_document(
    kb_id: UUID, body: ImportDocumentRequest, service: Service, caller: Caller
) -> DocumentResponse:
    try:
        return document_view(
            await service.import_document(
                kb_id, body.title, body.content, body.source, owner_id=caller
            )
        )
    except KnowledgeError as error:
        raise http_error(error) from None


@router.get("/{kb_id}/documents/{document_id}", response_model=DocumentResponse)
async def get_document(
    kb_id: UUID, document_id: UUID, service: Service, caller: Caller
) -> DocumentResponse:
    try:
        return document_view(await service.get(kb_id, document_id, owner_id=caller))
    except KnowledgeError as error:
        raise http_error(error) from None


@router.post("/{kb_id}/documents/{document_id}/index", response_model=DocumentResponse)
async def retry_document(
    kb_id: UUID, document_id: UUID, service: Service, caller: Caller
) -> DocumentResponse:
    try:
        return document_view(await service.retry(kb_id, document_id, owner_id=caller))
    except KnowledgeError as error:
        raise http_error(error) from None


@router.delete("/{kb_id}/documents/{document_id}", status_code=204)
async def delete_document(
    kb_id: UUID, document_id: UUID, service: Service, caller: Caller
) -> Response:
    try:
        await service.delete(kb_id, document_id, owner_id=caller)
        return Response(status_code=204)
    except KnowledgeError as error:
        raise http_error(error) from None


@router.post("/{kb_id}/search", response_model=SearchResponse)
async def search(
    kb_id: UUID, body: SearchRequest, service: Service, caller: Caller
) -> SearchResponse:
    try:
        results = await service.search(kb_id, body.query, body.top_k, owner_id=caller)
        return SearchResponse(results=[SearchResultResponse.model_validate(row) for row in results])
    except KnowledgeError as error:
        raise http_error(error) from None

"""会话 HTTP 适配；业务预检在 request scope 依赖中、发送响应头前完成。"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import aclosing, asynccontextmanager, suppress
from typing import Annotated
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent

from app.controllers.session_controller import CreateSessionRequest, MessageRequest
from app.core.dependencies import get_session_service
from app.routers.authentication import Caller
from app.services.session_service import PreparedTurn, SessionError, SessionService
from app.views.session_view import (
    AnswerResponse,
    HistoryResponse,
    SessionResponse,
    event_view,
    history_view,
)

router = APIRouter(
    prefix="/api/v1/sessions",
    tags=["sessions"],
    responses={
        401: {"description": "需要有效 Bearer Token"},
        503: {"description": "认证或业务依赖未配置/不可用"},
    },
)
Service = Annotated[SessionService, Depends(get_session_service)]


def http_error(error: SessionError) -> HTTPException:
    status = {
        "session_not_found": 404,
        "knowledge_base_not_found": 404,
        "document_not_found": 404,
        "knowledge_not_configured": 503,
        "index_incompatible": 409,
        "embedding_failed": 502,
        "embedding_invalid": 502,
        "invalid_citation": 502,
        "session_busy": 409,
        "session_needs_recovery": 409,
        "turn_limit_exceeded": 429,
        "budget_exceeded": 429,
        "upstream_failed": 502,
        "tool_failed": 502,
        "storage_unavailable": 503,
        "agent_not_configured": 503,
        "execution_timeout": 504,
        "internal_error": 500,
    }[error.code]
    return HTTPException(status, detail={"code": error.code, "message": error.message})


@asynccontextmanager
async def disconnect_scope(request: Request) -> AsyncIterator[anyio.CancelScope]:
    async def watch(scope: anyio.CancelScope) -> None:
        while True:
            if (await request.receive())["type"] == "http.disconnect":
                scope.cancel()
                return

    # 监听断连，不等待原生 SSE 的下一次心跳/send；取消范围仅包围执行。
    with anyio.CancelScope() as scope:
        watcher = asyncio.create_task(watch(scope))
        try:
            yield scope
        finally:
            watcher.cancel()
            with anyio.CancelScope(shield=True), suppress(asyncio.CancelledError):
                await watcher


async def prepared_turn(
    session_id: UUID,
    body: MessageRequest,
    service: Service,
    caller: Caller,
) -> AsyncIterator[PreparedTurn]:
    try:
        async with service.prepare(session_id, body.message, owner_id=caller) as turn:
            yield turn
    except SessionError as error:
        raise http_error(error) from None


Turn = Annotated[PreparedTurn, Depends(prepared_turn, scope="request")]


@router.post("", status_code=201, response_model=SessionResponse)
async def create_session(
    body: CreateSessionRequest, service: Service, caller: Caller
) -> SessionResponse:
    try:
        return SessionResponse(
            session_id=await service.create(tuple(body.knowledge_base_ids), owner_id=caller)
        )
    except SessionError as error:
        raise http_error(error) from None


@router.get(
    "/{session_id}/messages", response_model=HistoryResponse, response_model_exclude_none=True
)
async def history(session_id: UUID, service: Service, caller: Caller) -> HistoryResponse:
    try:
        return history_view(session_id, await service.history(session_id, owner_id=caller))
    except SessionError as error:
        raise http_error(error) from None


@router.post("/{session_id}/messages", response_model=AnswerResponse)
async def message(turn: Turn, service: Service, request: Request) -> AnswerResponse:
    try:
        async with disconnect_scope(request):
            async with aclosing(service.execute(turn)) as stream:
                async for event in stream:
                    if event.kind == "result":
                        return AnswerResponse(
                            session_id=turn.session.id,
                            answer=event.data["answer"],
                            citations=event.data["citations"],
                        )
    except SessionError as error:
        raise http_error(error) from None
    # 请求已断连，业务取消清理由 request scope 依赖执行。
    raise HTTPException(499, detail={"code": "execution_cancelled", "message": "请求已断连。"})


@router.post(
    "/{session_id}/messages/stream",
    response_class=EventSourceResponse,
    responses={
        code: {"description": description, "content": {"application/json": {}}}
        for code, description in {
            401: "需要有效 Bearer Token",
            404: "会话不存在或不可访问",
            409: "会话状态冲突",
            429: "轮数预算耗尽",
            503: "依赖不可用",
        }.items()
    },
    description="start → delta/tool → done 或 error。done 在 checkpoint 与公开结果提交后发出。"
    "delta: message_id/text；tool: tool_call_id/name/status；"
    "done: session_id/status/answer/citations；error: detail(code/message)。"
    "开流前为 HTTP JSON 错误；无终止事件的 EOF 表示结果未知，不自动重发。",
)
async def stream_message(
    turn: Turn,
    service: Service,
    request: Request,
) -> AsyncIterator[ServerSentEvent]:
    async with disconnect_scope(request):
        yield event_view("start", {"session_id": str(turn.session.id)})
        try:
            async with aclosing(service.execute(turn)) as stream:
                async for event in stream:
                    if event.kind == "result":
                        yield event_view(
                            "done",
                            AnswerResponse(
                                session_id=turn.session.id,
                                answer=event.data["answer"],
                                citations=event.data["citations"],
                            ),
                        )
                    else:
                        yield event_view(event.kind, event.data)
        except SessionError as error:
            yield event_view("error", {"detail": {"code": error.code, "message": error.message}})

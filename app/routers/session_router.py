"""会话 HTTP 适配；业务预检在 request scope 依赖中、发送响应头前完成。"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import aclosing, asynccontextmanager, suppress
from typing import Annotated
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.sse import EventSourceResponse, ServerSentEvent

from app.controllers.session_controller import (
    CreateSessionRequest,
    MessageRequest,
    RenameSessionRequest,
    ResumeApprovalRequest,
    SessionListQuery,
)
from app.core.dependencies import get_session_service
from app.routers.authentication import Caller
from app.services.session_service import PreparedTurn, SessionError, SessionService
from app.views.session_view import (
    AnswerResponse,
    ApprovalRequiredResponse,
    ApprovalResponse,
    HistoryResponse,
    SessionItem,
    SessionListResponse,
    SessionResponse,
    approval_view,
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
RESUME_ERRORS = {
    code: {"description": description, "content": {"application/json": {}}}
    for code, description in {
        404: "会话或审批不存在/不可访问",
        409: "审批已处理、执行冲突或 checkpoint 不匹配",
        410: "审批已过期",
        429: "本轮模型预算耗尽",
        502: "模型或工具未返回可用结果",
        503: "依赖不可用",
        504: "本轮剩余执行时间耗尽",
    }.items()
}


def http_error(error: SessionError) -> HTTPException:
    status = {
        "session_not_found": 404,
        "approval_not_found": 404,
        "approval_pending": 409,
        "approval_consumed": 409,
        "approval_expired": 410,
        "approval_checkpoint_mismatch": 409,
        "approval_not_configured": 503,
        "document_busy": 409,
        "knowledge_base_not_found": 404,
        "knowledge_base_busy": 409,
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


async def prepared_resume(
    session_id: UUID,
    approval_id: UUID,
    body: ResumeApprovalRequest,
    service: Service,
    caller: Caller,
) -> AsyncIterator[PreparedTurn]:
    try:
        async with service.prepare(
            session_id, None, owner_id=caller, resume=(approval_id, body.decision)
        ) as turn:
            yield turn
    except SessionError as error:
        raise http_error(error) from None


ResumeTurn = Annotated[PreparedTurn, Depends(prepared_resume, scope="request")]


@router.get("/{session_id}/approval", response_model=ApprovalResponse)
async def current_approval(session_id: UUID, service: Service, caller: Caller) -> ApprovalResponse:
    try:
        return approval_view(session_id, await service.approval(session_id, owner_id=caller))
    except SessionError as error:
        raise http_error(error) from None


@router.get("/{session_id}/approvals/{approval_id}", response_model=ApprovalResponse)
async def get_approval(
    session_id: UUID, approval_id: UUID, service: Service, caller: Caller
) -> ApprovalResponse:
    try:
        return approval_view(
            session_id, await service.approval(session_id, owner_id=caller, approval_id=approval_id)
        )
    except SessionError as error:
        raise http_error(error) from None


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


async def json_result(
    turn: PreparedTurn, service: SessionService, request: Request, response: Response
) -> AnswerResponse | ApprovalRequiredResponse:
    try:
        async with disconnect_scope(request):
            async with aclosing(service.execute(turn)) as stream:
                async for event in stream:
                    if event.kind == "interrupt":
                        response.status_code = 202
                        return ApprovalRequiredResponse(session_id=turn.session.id, **event.data)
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


async def sse_result(
    turn: PreparedTurn,
    service: SessionService,
    request: Request,
) -> AsyncIterator[ServerSentEvent]:
    async with disconnect_scope(request):
        yield event_view("start", {"session_id": str(turn.session.id)})
        try:
            async with aclosing(service.execute(turn)) as stream:
                async for event in stream:
                    if event.kind == "interrupt":
                        yield event_view(
                            "interrupt",
                            ApprovalRequiredResponse(session_id=turn.session.id, **event.data),
                        )
                    elif event.kind == "result":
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


@router.post(
    "/{session_id}/messages",
    response_model=AnswerResponse | ApprovalRequiredResponse,
    responses={202: {"model": ApprovalRequiredResponse, "description": "等待所有者审批"}},
)
async def message(
    turn: Turn, service: Service, request: Request, response: Response
) -> AnswerResponse | ApprovalRequiredResponse:
    return await json_result(turn, service, request, response)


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
    description="start → delta/tool → done、interrupt 或 error。"
    "done 在 checkpoint 与公开结果提交后发出。"
    "delta: message_id/text；tool: tool_call_id/name/status；"
    "done: session_id/status/answer/citations；error: detail(code/message)。"
    "开流前为 HTTP JSON 错误；无终止事件的 EOF 表示结果未知，不自动重发。",
)
async def stream_message(
    turn: Turn, service: Service, request: Request
) -> AsyncIterator[ServerSentEvent]:
    async with aclosing(sse_result(turn, service, request)) as stream:
        async for event in stream:
            yield event


@router.post(
    "/{session_id}/approvals/{approval_id}/resume",
    response_model=AnswerResponse,
    responses=RESUME_ERRORS,
)
async def resume_approval(
    turn: ResumeTurn, service: Service, request: Request, response: Response
) -> AnswerResponse:
    return await json_result(turn, service, request, response)


@router.post(
    "/{session_id}/approvals/{approval_id}/resume/stream",
    response_class=EventSourceResponse,
    description="批准或拒绝原样提案后恢复同一轮；重复提交 409，过期 410。",
    responses=RESUME_ERRORS,
)
async def stream_resume_approval(
    turn: ResumeTurn, service: Service, request: Request
) -> AsyncIterator[ServerSentEvent]:
    async with aclosing(sse_result(turn, service, request)) as stream:
        async for event in stream:
            yield event


@router.get("", response_model=SessionListResponse)
async def list_sessions(
    params: Annotated[SessionListQuery, Query()], service: Service, caller: Caller
) -> SessionListResponse:
    try:
        rows = await service.list_owned(
            params.query, params.limit + 1, params.offset, owner_id=caller
        )
        return SessionListResponse(
            items=[
                SessionItem(
                    session_id=row.id,
                    name=row.name,
                    status=row.status,
                    knowledge_base_ids=list(row.knowledge_base_ids),
                )
                for row in rows[: params.limit]
            ],
            limit=params.limit,
            offset=params.offset,
            has_more=len(rows) > params.limit,
        )
    except SessionError as error:
        raise http_error(error) from None


@router.patch("/{session_id}", status_code=204)
async def rename_session(
    session_id: UUID, body: RenameSessionRequest, service: Service, caller: Caller
) -> Response:
    try:
        await service.manage(session_id, owner_id=caller, name=body.name)
        return Response(status_code=204)
    except SessionError as error:
        raise http_error(error) from None


@router.delete("/{session_id}", status_code=204)
async def delete_session(session_id: UUID, service: Service, caller: Caller) -> Response:
    try:
        await service.manage(session_id, owner_id=caller)
        return Response(status_code=204)
    except SessionError as error:
        raise http_error(error) from None

"""公开 JSON 与原生 SSE 事件表达。"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi.sse import ServerSentEvent
from pydantic import BaseModel

from app.models.approval import Approval
from app.models.session import PublicMessage


class SessionResponse(BaseModel):
    session_id: UUID


class CitationResponse(BaseModel):
    id: str
    knowledge_base_id: UUID
    document_id: UUID
    chunk_id: UUID
    title: str
    source: str


class AnswerResponse(SessionResponse):
    status: Literal["completed"] = "completed"
    answer: str
    citations: list[CitationResponse] = []


class ApprovalRequiredResponse(SessionResponse):
    status: Literal["awaiting_approval"] = "awaiting_approval"
    approval_id: UUID
    expires_at: datetime


class ApprovalResponse(SessionResponse):
    approval_id: UUID
    status: Literal["pending", "approved", "rejected", "expired"]
    expires_at: datetime
    action: dict
    document_id: UUID


def approval_view(id: UUID, approval: Approval) -> ApprovalResponse:
    return ApprovalResponse(
        session_id=id,
        approval_id=approval.id,
        status=approval.status,
        expires_at=approval.expires_at,
        action=approval.action,
        document_id=approval.document_id,
    )


class MessageResponse(BaseModel):
    role: Literal["user", "assistant"]
    content: str
    citations: list[CitationResponse] | None = None


class HistoryResponse(SessionResponse):
    messages: list[MessageResponse]


def history_view(id: UUID, messages: list[PublicMessage]) -> HistoryResponse:
    return HistoryResponse(
        session_id=id,
        messages=[
            MessageResponse(
                role=m.role,
                content=m.content,
                citations=list(m.citations) if m.role == "assistant" else None,
            )
            for m in messages
        ],
    )


def event_view(kind: str, data) -> ServerSentEvent:
    return ServerSentEvent(event=kind, data=data)


class SessionItem(SessionResponse):
    name: str
    status: str
    knowledge_base_ids: list[UUID]


class SessionListResponse(BaseModel):
    items: list[SessionItem]
    limit: int
    offset: int
    has_more: bool

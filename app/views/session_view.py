"""公开 JSON 与原生 SSE 事件表达。"""

from typing import Literal
from uuid import UUID

from fastapi.sse import ServerSentEvent
from pydantic import BaseModel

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

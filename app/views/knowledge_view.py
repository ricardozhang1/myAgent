"""知识公开结果，不向 HTTP 暴露原文、索引连接或内部配置。"""

from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.models.knowledge import Document, KnowledgeBase


class KnowledgeBaseResponse(BaseModel):
    knowledge_base_id: UUID


class DocumentResponse(BaseModel):
    document_id: UUID
    knowledge_base_id: UUID
    title: str
    source: str
    status: str
    error_code: str | None = None
    error_message: str | None = None


def document_view(doc: Document) -> DocumentResponse:
    return DocumentResponse(
        document_id=doc.id,
        knowledge_base_id=doc.knowledge_base_id,
        title=doc.title,
        source=doc.source,
        status=doc.status,
        error_code=doc.error_code,
        error_message=doc.error_message,
    )


class SearchResultResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    knowledge_base_id: UUID
    document_id: UUID
    chunk_id: UUID
    content: str
    title: str
    source: str
    score: float


class SearchResponse(BaseModel):
    results: list[SearchResultResponse]


class KnowledgeBaseItem(KnowledgeBaseResponse):
    name: str
    status: str


def base_view(kb: KnowledgeBase) -> KnowledgeBaseItem:
    return KnowledgeBaseItem(knowledge_base_id=kb.id, name=kb.name, status=kb.status)


class KnowledgeBaseListResponse(BaseModel):
    items: list[KnowledgeBaseItem]
    limit: int
    offset: int
    has_more: bool


class DocumentListResponse(BaseModel):
    items: list[DocumentResponse]
    limit: int
    offset: int
    has_more: bool

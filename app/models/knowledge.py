"""知识元数据与可回查片段。"""

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class KnowledgeBase:
    id: UUID
    name: str
    embedding_identity: dict
    embedding_dimension: int
    chunking_config: dict
    index_config: dict
    index_version: int = 1
    owner_id: UUID | None = None
    status: str = "active"


@dataclass(frozen=True)
class Document:
    id: UUID
    knowledge_base_id: UUID
    title: str
    source: str
    content: str
    status: str
    index_version: int = 1
    error_code: str | None = None
    error_message: str | None = None


@dataclass(frozen=True)
class Chunk:
    id: UUID
    document_id: UUID
    chunk_index: int
    content: str
    index_version: int = 1


@dataclass(frozen=True)
class SearchResult:
    knowledge_base_id: UUID
    document_id: UUID
    chunk_id: UUID
    content: str
    title: str
    source: str
    score: float

"""会话与公开执行数据。"""

from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID


@dataclass(frozen=True)
class Session:
    id: UUID
    thread_id: str
    status: Literal["active", "needs_recovery", "awaiting_approval", "deleted"]
    knowledge_base_ids: tuple[UUID, ...] = ()
    owner_id: UUID | None = None
    name: str = ""


@dataclass(frozen=True)
class PublicMessage:
    role: Literal["user", "assistant"]
    content: str
    citations: tuple[dict[str, str], ...] = ()


@dataclass(frozen=True)
class AgentEvent:
    kind: Literal["delta", "tool", "result", "interrupt"]
    data: dict[str, object]


@dataclass
class KnowledgeContext:
    knowledge_base_ids: tuple[UUID, ...] = ()
    knowledge_bases: tuple[tuple[str, str], ...] = ()
    evidence: dict[str, dict[str, str]] = field(default_factory=dict)
    model_calls: int = 0
    owner_id: UUID | None = None
    write_requested: bool = False
    approved_memory: dict | None = None
    approved_import: dict | None = None
    approved_python: dict | None = None
    approved_shell: dict | None = None
    approved_file_write: dict | None = None

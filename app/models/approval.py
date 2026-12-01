"""审批快照与知识入库的纯数据结构。"""

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class KnowledgeImport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    knowledge_base_id: UUID
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    content: Annotated[str, Field(min_length=1, max_length=100000, pattern=r"\S")]
    source: str = Field(default="", max_length=200)


@dataclass(frozen=True)
class Approval:
    id: UUID
    turn_id: UUID
    interrupt_id: str
    tool_call_id: str
    action: dict
    execution_context: dict
    document_id: UUID
    status: Literal["pending", "approved", "rejected", "expired"]
    expires_at: datetime
    decided_by: UUID | None = None

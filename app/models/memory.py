"""所有者长期记忆的纯数据。"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class MemoryProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=1000, pattern=r"\S")


@dataclass(frozen=True)
class Memory:
    id: UUID
    content: str
    created_at: datetime

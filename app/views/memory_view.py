"""记忆公开响应。"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class MemoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    content: str
    created_at: datetime

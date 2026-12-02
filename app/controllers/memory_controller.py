"""记忆请求纯参数校验。"""

from pydantic import BaseModel, ConfigDict, Field


class CreateMemoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=1000, pattern=r"\S")


class MemoryQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(default="", max_length=200)
    limit: int = Field(default=10, ge=1, le=20)
    offset: int = Field(default=0, ge=0)

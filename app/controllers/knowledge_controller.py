"""知识 HTTP 参数校验。"""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Content = Annotated[str, StringConstraints(min_length=1, max_length=100000, pattern=r"\S")]
Query = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20000)]


class CreateKnowledgeBaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name


class ImportDocumentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Name
    content: Content
    source: str = Field(default="", max_length=200)


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: Query
    top_k: int = Field(default=5, ge=1, le=20)

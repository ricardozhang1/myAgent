"""知识 HTTP 参数校验。"""

from typing import Annotated, Literal

from fastapi import UploadFile
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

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


class UploadDocumentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file: UploadFile
    title: Name
    source: str | None = Field(default=None, max_length=200)

    @field_validator("file")
    @classmethod
    def validate_filename(cls, file: UploadFile) -> UploadFile:
        # 文件名只作来源标签，去掉客户端可能附带的目录。
        filename = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
        if not filename or len(filename) > 200 or any(ord(c) < 32 for c in filename):
            raise ValueError("文件名须为 1–200 字符，且不能含控制字符。")
        file.filename = filename
        return file


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: Query
    top_k: int = Field(default=5, ge=1, le=20)


class KnowledgeListQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(default="", max_length=200)
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class DocumentListQuery(KnowledgeListQuery):
    status: (
        Literal["indexing", "ready", "failed", "deleting", "delete_failed", "deleted"] | None
    ) = None


class EditDocumentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Name
    source: str = Field(max_length=200)

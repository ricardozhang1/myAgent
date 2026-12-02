"""服务端配置；实例化时读取环境，导入时不读取配置。"""

from pathlib import Path
from typing import Annotated
from uuid import UUID

from pydantic import Field, HttpUrl, PostgresDsn, SecretStr, StringConstraints
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    database_url: PostgresDsn | None = None
    auth_tokens: dict[Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")], UUID] = Field(
        default_factory=dict, repr=False
    )
    milvus_uri: HttpUrl | None = None
    milvus_token: SecretStr = SecretStr("")
    milvus_database: str = "default"
    storage_timeout_seconds: float = Field(default=3, gt=0, le=30)
    python_sandbox_image: (
        Annotated[str, StringConstraints(pattern=r"^sha256:[0-9a-f]{64}$")] | None
    ) = None
    shell_sandbox_image: (
        Annotated[str, StringConstraints(pattern=r"^sha256:[0-9a-f]{64}$")] | None
    ) = None
    file_output_root: Path | None = None
    workspace_root: Path | None = None
    runtime_skills_root: Path | None = None
    summary_trigger_tokens: int = Field(default=8000, ge=1)
    summary_keep_messages: int = Field(default=6, ge=1)
    credential_directories: tuple[str, ...] = (".credentials", "credentials")

    llm_base_url: HttpUrl | None = None
    llm_api_key: SecretStr | None = None
    llm_model: str | None = Field(default=None, min_length=1)
    embedding_base_url: HttpUrl | None = None
    embedding_api_key: SecretStr | None = None
    embedding_model: str | None = Field(default=None, min_length=1)
    embedding_dimension: int | None = Field(default=None, gt=0)

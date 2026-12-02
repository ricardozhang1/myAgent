"""审批文件写入规则；仅操作服务端专用、按所有者隔离的输出目录。"""

import asyncio
from hashlib import sha256
from uuid import UUID

from app.models.approval import FileWrite
from app.repos.file_repo import FileRepo


class FileWriteError(ValueError):
    """文件写入规则拒绝操作。"""


class FileService:
    def __init__(self, repo: FileRepo) -> None:
        self.repo = repo
        self.lock = asyncio.Lock()

    def validate(self, proposal: FileWrite) -> None:
        # 首版只允许单层普通输出名，拒绝隐藏文件和凭据名称。
        name = proposal.path
        if (
            name in {"", ".", ".."}
            or "/" in name
            or "\\" in name
            or name.startswith(".")
            or "\0" in name
            or name.casefold().endswith((".pem", ".key", ".p12", ".pfx"))
            or name.casefold().startswith(("id_rsa", "id_ed25519", "credentials"))
        ):
            raise FileWriteError("只允许隔离输出目录内的普通文件名")
        if "\0" in proposal.content:
            raise FileWriteError("只允许文本")

    async def write(self, proposal: FileWrite, *, owner_id: UUID) -> dict:
        self.validate(proposal)
        # 同进程工具不能并发覆盖。同步小文件 I/O 确保取消后不会遗留后台写线程。
        async with self.lock:
            current = self.repo.read(owner_id, proposal.path)
            digest = sha256(current).hexdigest() if current is not None else None
            if digest != proposal.expected_sha256:
                raise FileWriteError("文件已变化或摘要不匹配，未写入")
            text = (
                current.decode("utf-8") if current is not None and proposal.mode == "append" else ""
            ) + proposal.content
            if len(text) > 20000:
                raise FileWriteError("文件超过 20000 字符")
            data = text.encode("utf-8")
            self.repo.write(owner_id, proposal.path, data)
            return {"path": proposal.path, "bytes": len(data), "sha256": sha256(data).hexdigest()}

    async def read(self, path: str, *, owner_id: UUID) -> dict:
        self.validate(FileWrite(path=path, content=""))
        async with self.lock:
            data = self.repo.read(owner_id, path)
            if data is None:
                return {"path": path, "exists": False, "sha256": None}
            content = data.decode("utf-8")
            if len(content) > 20000 or "\0" in content:
                raise FileWriteError("文件不是预算内文本")
            return {
                "path": path,
                "exists": True,
                "content": content,
                "sha256": sha256(data).hexdigest(),
            }

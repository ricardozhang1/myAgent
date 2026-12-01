"""受限只读文件工具；逐层打开目录并拒绝符号链接。"""

import asyncio
import fnmatch
import os
import stat
from pathlib import Path
from time import monotonic
from typing import NoReturn

from langchain.tools import tool
from langchain_core.tools import BaseTool


class FileToolError(Exception):
    """文件权限、格式或输出预算错误。"""


class WorkspaceFiles:
    def __init__(self, root: Path, credential_directories: tuple[str, ...]) -> None:
        self.root = root.resolve()
        self.denied = {
            name.casefold() for name in (".git", ".ssh", ".aws", ".gnupg", *credential_directories)
        }

    def allowed(self, part: str) -> bool:
        part = part.casefold()
        return not (
            part in self.denied
            or part in {"", ".", ".."}
            or part.startswith(".env")
            or part.lower().endswith((".pem", ".key", ".p12", ".pfx"))
            or part.startswith(("id_rsa", "id_dsa", "id_ecdsa"))
            or part.startswith("id_ed25519")
        )

    def read(self, path: str) -> str:
        parts = path.split("/")
        if Path(path).is_absolute() or not all(self.allowed(part) for part in parts):
            raise FileToolError("文件路径不在允许范围")
        try:
            fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError:
            raise FileToolError("工作区不可读取") from None
        try:
            for i, part in enumerate(parts):
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                if i < len(parts) - 1:
                    flags |= os.O_DIRECTORY
                child = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = child
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise FileToolError("只允许读取普通文本文件")
            with os.fdopen(fd, "rb", closefd=False) as stream:
                data = stream.read(80001)
            if len(data) > 80000:
                raise FileToolError("文件超过输出预算")
            text = data.decode("utf-8")
            if len(text) > 20000 or "\0" in text:
                raise FileToolError("文件超过输出预算或不是文本")
            return text
        except (OSError, UnicodeError):
            raise FileToolError("文件不可读取或不是 UTF-8 文本") from None
        finally:
            os.close(fd)

    def glob(self, pattern: str) -> str:
        if Path(pattern).is_absolute() or ".." in pattern.split("/"):
            raise FileToolError("匹配路径不在允许范围")
        matches = []
        length = 0
        deadline = monotonic() + 2

        def fail(error: OSError) -> NoReturn:
            raise FileToolError("工作区不可读取") from None

        # fwalk 使用目录描述符，且不跟随符号链接。
        for directory, dirs, files, fd in os.fwalk(self.root, follow_symlinks=False, onerror=fail):
            if monotonic() > deadline:
                raise FileToolError("工作区扫描超过时限")
            dirs[:] = [d for d in dirs if self.allowed(d)]
            for name in sorted(files):
                if monotonic() > deadline:
                    raise FileToolError("工作区扫描超过时限")
                if not self.allowed(name):
                    continue
                if not stat.S_ISREG(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode):
                    continue
                relative = str(Path(directory, name).relative_to(self.root))
                if fnmatch.fnmatchcase(relative, pattern):
                    length += len(relative) + 1
                    if length > 20000:
                        raise FileToolError("匹配结果超过输出预算")
                    matches.append(relative)
        return "\n".join(sorted(matches))


def create_file_tools(root: Path, credential_directories: tuple[str, ...]) -> list[BaseTool]:
    files = WorkspaceFiles(root, credential_directories)

    @tool
    async def read_file(path: str) -> str:
        """读取工作区内相对路径的 UTF-8 文本，最多 20000 字符，拒绝凭据和符号链接。"""
        return await asyncio.to_thread(files.read, path)

    @tool
    async def glob(pattern: str) -> str:
        """按相对路径 glob 模式列出工作区普通文件；不读取内容，不列出凭据。"""
        try:
            return await asyncio.to_thread(files.glob, pattern)
        except OSError:
            raise FileToolError("工作区不可读取") from None

    return [read_file, glob]

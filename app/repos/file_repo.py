"""隔离目录内的文件读写；目录描述符避免跟随符号链接。"""

import os
import stat
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID, uuid4


class FileRepo:
    def __init__(self, root: Path) -> None:
        self.root = root

    @contextmanager
    def directory(self, owner_id: UUID):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            try:
                os.mkdir(str(owner_id), mode=0o700, dir_fd=fd)
            except FileExistsError:
                pass
            child = os.open(str(owner_id), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
            yield fd
        finally:
            os.close(fd)

    def read(self, owner_id: UUID, name: str) -> bytes | None:
        with self.directory(owner_id) as directory:
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            except FileNotFoundError:
                return None
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise ValueError("只允许普通文件")
                data = stream.read(80001)
                if len(data) > 80000:
                    raise ValueError("文件超过大小上限")
                return data

    def write(self, owner_id: UUID, name: str, data: bytes) -> None:
        with self.directory(owner_id) as directory:
            temporary = f".write-{uuid4()}"
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
            finally:
                try:
                    os.unlink(temporary, dir_fd=directory)
                except FileNotFoundError:
                    pass

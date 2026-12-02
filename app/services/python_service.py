"""Python 执行业务：验证输入文件归属与审批后的摘要。"""

from uuid import UUID

from app.models.approval import FileWrite, PythonExecution
from app.runners.python_runner import PythonRunner
from app.services.file_service import FileService, FileWriteError


class PythonService:
    def __init__(self, runner: PythonRunner, files: FileService | None = None) -> None:
        self.runner = runner
        self.files = files

    def validate(self, proposal: PythonExecution) -> None:
        if proposal.inputs and self.files is None:
            raise FileWriteError("输入文件服务未配置")
        for name in proposal.inputs:
            self.files.validate(FileWrite(path=name, content=""))

    async def execute(self, proposal: PythonExecution, *, owner_id: UUID) -> dict:
        self.validate(proposal)
        inputs = {}
        for name, digest in proposal.inputs.items():
            result = await self.files.read(name, owner_id=owner_id)
            if not result["exists"] or result["sha256"] != digest:
                raise FileWriteError("输入文件不存在或审批后已变化")
            inputs[name] = result["content"]
        return await self.runner.run(proposal.code, inputs)

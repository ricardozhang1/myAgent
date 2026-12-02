"""Shell 执行业务：验证输入文件归属与审批后的摘要。"""

from uuid import UUID

from app.models.approval import FileWrite, ShellExecution
from app.runners.shell_runner import ShellRunner
from app.services.file_service import FileService, FileWriteError


class ShellService:
    def __init__(self, runner: ShellRunner, files: FileService | None = None) -> None:
        self.runner = runner
        self.files = files

    def validate(self, proposal: ShellExecution) -> None:
        if proposal.inputs and self.files is None:
            raise FileWriteError("输入文件服务未配置")
        for name in proposal.inputs:
            self.files.validate(FileWrite(path=name, content=""))

    async def execute(self, proposal: ShellExecution, *, owner_id: UUID) -> dict:
        self.validate(proposal)
        inputs = {}
        for name, digest in proposal.inputs.items():
            result = await self.files.read(name, owner_id=owner_id)
            if not result["exists"] or result["sha256"] != digest:
                raise FileWriteError("输入文件不存在或审批后已变化")
            inputs[name] = result["content"]
        return await self.runner.run(proposal.command, inputs)

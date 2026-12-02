"""通过既有一次性容器运行 /bin/sh，命令不进入宿主 Shell。"""

from app.runners.python_runner import PythonRunner


class ShellRunner:
    def __init__(self, image: str, *, timeout: float = 30) -> None:
        self.runner = PythonRunner(image, timeout=timeout)

    async def run(self, command: str, inputs: dict[str, str]) -> dict:
        # Python 引导程序准备输入副本后替换为 Shell，沿用容器输出与清理限制。
        code = f"import os; os.execv('/bin/sh', ['sh', '-c', {command!r}])"
        return await self.runner.run(code, inputs)

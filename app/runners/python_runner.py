"""一次性 Docker 进程，不使用宿主 Shell、挂载或环境变量透传。"""

import asyncio
import json
from uuid import uuid4

# 固定引导程序通过 stdin 接收数据；用户代码不进入 Docker 参数。
BOOTSTRAP = """import json, os, pathlib, sys
os.dup2(1, 2)
payload = json.load(sys.stdin)
for name, content in payload["inputs"].items():
    pathlib.Path(name).write_text(content, encoding="utf-8")
exec(compile(payload["code"], "<approved-script>", "exec"), {"__name__": "__main__"})
"""


class PythonRunner:
    def __init__(self, image: str, *, timeout: float = 30) -> None:
        self.image = image
        self.timeout = timeout

    async def run(self, code: str, inputs: dict[str, str]) -> dict:
        name = f"myagent-python-{uuid4().hex}"
        process = None
        try:
            async with asyncio.timeout(self.timeout):
                process = await asyncio.create_subprocess_exec(
                    "docker",
                    "run",
                    "--rm",
                    "--pull=never",
                    "--name",
                    name,
                    "--network=none",
                    "--read-only",
                    "--user=65534:65534",
                    "--cap-drop=ALL",
                    "--security-opt=no-new-privileges",
                    "--memory=128m",
                    "--memory-swap=128m",
                    "--cpus=1",
                    "--pids-limit=32",
                    "--ulimit",
                    "fsize=1048576:1048576",
                    "--log-driver=none",
                    "--tmpfs",
                    "/work:rw,noexec,nosuid,nodev,size=16m,mode=1777",
                    "--workdir=/work",
                    "--entrypoint=python3",
                    "-i",
                    self.image,
                    "-I",
                    "-B",
                    "-c",
                    BOOTSTRAP,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    # 脚本 stderr 在容器内合并；宿主 gRPC fork/CLI 诊断留在服务日志。
                    stderr=None,
                )

                async def collect():
                    data = bytearray()
                    while chunk := await process.stdout.read(4096):
                        data.extend(chunk)
                        if len(data) > 20000:
                            raise ValueError("Python 输出超过 20000 字节")
                    return bytes(data)

                async def send():
                    process.stdin.write(json.dumps({"code": code, "inputs": inputs}).encode())
                    await process.stdin.drain()
                    process.stdin.close()

                async with asyncio.TaskGroup() as tasks:
                    output = tasks.create_task(collect())
                    tasks.create_task(send())
                status = await process.wait()
                if status != 0:
                    raise ValueError("隔离 Python 执行失败")
                return {"exit_code": status, "output": output.result().decode("utf-8", "replace")}
        finally:
            # 断连、超时或输出超限时也必须销毁容器，不仅终止 Docker 客户端。
            async def cleanup():
                remover = await asyncio.create_subprocess_exec(
                    "docker",
                    "rm",
                    "-f",
                    name,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                try:
                    await asyncio.wait_for(remover.wait(), 10)
                except TimeoutError:
                    remover.kill()
                    await remover.wait()
                    raise RuntimeError("隔离容器清理超时") from None
                if process is not None and process.returncode is None:
                    process.kill()
                    # 终止后排空管道，避免高输出进程的 wait 等待未消费缓冲区。
                    await process.communicate()

            cleanup_task = asyncio.create_task(cleanup())
            try:
                await asyncio.shield(cleanup_task)
            except asyncio.CancelledError:
                await cleanup_task
                raise

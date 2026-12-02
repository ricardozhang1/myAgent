"""Python 执行的 HTTP 审批与显式 Docker 集成验证。"""

import asyncio
import json
import os
from hashlib import sha256
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessageChunk, ToolMessage
from langchain_core.outputs import ChatGenerationChunk
from test_approvals import ImportModel, import_service
from test_sessions import make_app

from app.agent.tools.python_execution import create_python_tool
from app.models.approval import FileWrite, PythonExecution
from app.repos.file_repo import FileRepo
from app.runners.python_runner import PythonRunner
from app.services.file_service import FileService
from app.services.python_service import PythonService


class PythonModel(ImportModel):
    target: str = "unused"

    async def _astream(self, messages, **kwargs):
        if isinstance(messages[-1], ToolMessage):
            yield ChatGenerationChunk(message=AIMessageChunk(content="处理完成"))
        else:
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="申请运行",
                    tool_call_chunks=[
                        {
                            "id": str(uuid4()),
                            "index": 0,
                            "name": "run_python",
                            "args": json.dumps({"proposal": {"code": "print('secret-result')"}}),
                        }
                    ],
                )
            )


class RecordingRunner:
    def __init__(self):
        self.calls = []

    async def run(self, code, inputs):
        self.calls.append((code, inputs))
        return {"exit_code": 0, "output": "secret-result"}


@pytest.mark.parametrize("decision", ["approve", "reject"])
async def test_python_http_approval(decision):
    runner = RecordingRunner()
    python = PythonService(runner)
    service, _, _ = import_service(
        model=PythonModel(), extra_tools=[create_python_tool(python.execute)]
    )
    service.python = python
    async with AsyncClient(
        transport=ASGITransport(app=make_app(service)), base_url="http://test"
    ) as client:
        session = (await client.post("/api/v1/sessions", json={})).json()["session_id"]
        base = f"/api/v1/sessions/{session}"
        response = await client.post(base + "/messages/stream", json={"message": "运行脚本"})
        from test_sessions import parse_events

        events = parse_events(response.text)
        assert events[-1][0] == "interrupt", response.text
        assert "secret-result" not in response.text
        approval_id = events[-1][1]["approval_id"]
        assert runner.calls == []
        approval = await client.get(base + f"/approvals/{approval_id}")
        assert "secret-result" in approval.text
        response = await client.post(
            base + f"/approvals/{approval_id}/resume/stream", json={"decision": decision}
        )
        assert parse_events(response.text)[-1][0] == "done", response.text
        assert "secret-result" not in response.text
        assert len(runner.calls) == (1 if decision == "approve" else 0)
        repeat = await client.post(
            base + f"/approvals/{approval_id}/resume", json={"decision": decision}
        )
        assert repeat.status_code == 409


async def test_python_input_ownership_and_digest(tmp_path):
    runner = RecordingRunner()
    files = FileService(FileRepo(tmp_path))
    python = PythonService(runner, files)
    alice, bob = uuid4(), uuid4()
    result = await files.write(FileWrite(path="data.txt", content="原始数据"), owner_id=alice)
    proposal = PythonExecution(
        code="print(open('data.txt').read())", inputs={"data.txt": result["sha256"]}
    )
    with pytest.raises(ValueError):
        await python.execute(proposal, owner_id=bob)
    await python.execute(proposal, owner_id=alice)
    assert runner.calls[-1][1] == {"data.txt": "原始数据"}
    await files.write(
        FileWrite(path="data.txt", content="变化", expected_sha256=result["sha256"]), owner_id=alice
    )
    with pytest.raises(ValueError):
        await python.execute(proposal, owner_id=alice)
    for name in ["../x", ".env", "/tmp/x", "id_rsa", "a/b"]:
        with pytest.raises(ValueError):
            python.validate(PythonExecution(code="pass", inputs={name: sha256(b"").hexdigest()}))
    assert len(runner.calls) == 1


@pytest.mark.integration
async def test_real_docker_python():
    image = os.environ.get("MYAGENT_TEST_PYTHON_IMAGE")
    if not image:
        pytest.skip("显式配置独立一次性 Docker 镜像后执行")
    runner = PythonRunner(image, timeout=10)
    code = """import os, pathlib, socket
assert os.getuid() == 65534
assert not pathlib.Path('/var/run/docker.sock').exists()
assert not pathlib.Path('/Users').exists()
assert 'LLM_API_KEY' not in os.environ
try:
    pathlib.Path('/escape').write_text('x')
except OSError:
    pass
else:
    raise AssertionError('root writable')
try:
    socket.create_connection(('1.1.1.1', 443), timeout=0.2)
except OSError:
    pass
else:
    raise AssertionError('network available')
print(sum(int(x) for x in pathlib.Path('data.txt').read_text().split()))
"""
    assert (await runner.run(code, {"data.txt": "1 2 3"}))["output"].strip() == "6"
    with pytest.raises(ValueError):
        await runner.run("raise RuntimeError('failure')", {})
    with pytest.raises(ExceptionGroup):
        await runner.run("print('x' * 30000)", {})
    runner.timeout = 1
    with pytest.raises(TimeoutError):
        await runner.run("while True: pass", {})
    task = asyncio.create_task(PythonRunner(image).run("import time; time.sleep(30)", {}))
    await asyncio.sleep(0.5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    process = await asyncio.create_subprocess_exec(
        "docker",
        "ps",
        "-aq",
        "--filter",
        "name=myagent-python-",
        stdout=asyncio.subprocess.PIPE,
    )
    stdout, _ = await process.communicate()
    assert stdout.strip() == b""

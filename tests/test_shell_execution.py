"""Shell 执行的 HTTP 审批与显式 Docker 集成验证。"""

import asyncio
import json
import os
import shlex
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessageChunk, ToolMessage
from langchain_core.outputs import ChatGenerationChunk
from test_approvals import ImportModel, import_service
from test_sessions import make_app

from app.agent.tools.shell_execution import create_shell_tool
from app.models.approval import FileWrite, ShellExecution
from app.repos.file_repo import FileRepo
from app.runners.shell_runner import ShellRunner
from app.services.file_service import FileService
from app.services.shell_service import ShellService


class ShellModel(ImportModel):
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
                            "name": "run_shell",
                            "args": json.dumps({"proposal": {"command": "printf secret-result"}}),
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
async def test_shell_http_approval(decision):
    runner = RecordingRunner()
    shell = ShellService(runner)
    service, _, _ = import_service(
        model=ShellModel(), extra_tools=[create_shell_tool(shell.execute)]
    )
    service.shell = shell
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


async def test_shell_input_ownership_and_digest(tmp_path):
    runner = RecordingRunner()
    files = FileService(FileRepo(tmp_path))
    shell = ShellService(runner, files)
    alice, bob = uuid4(), uuid4()
    result = await files.write(FileWrite(path="data.txt", content="原始数据"), owner_id=alice)
    proposal = ShellExecution(command="cat data.txt", inputs={"data.txt": result["sha256"]})
    with pytest.raises(ValueError):
        await shell.execute(proposal, owner_id=bob)
    await shell.execute(proposal, owner_id=alice)
    assert runner.calls[-1][1] == {"data.txt": "原始数据"}
    await files.write(
        FileWrite(path="data.txt", content="变化", expected_sha256=result["sha256"]), owner_id=alice
    )
    with pytest.raises(ValueError):
        await shell.execute(proposal, owner_id=alice)
    for name in ["../x", ".env", "/tmp/x", "id_rsa", "a/b"]:
        with pytest.raises(ValueError):
            shell.validate(ShellExecution(command="true", inputs={name: sha256(b"").hexdigest()}))
    assert len(runner.calls) == 1


@pytest.mark.integration
async def test_real_docker_shell():
    image = os.environ.get("MYAGENT_TEST_SHELL_IMAGE")
    if not image:
        pytest.skip("显式配置含 Python3 与 /bin/sh 的可信本地镜像后执行")
    runner = ShellRunner(image, timeout=10)
    command = """set -eu
[ "$(id -u)" = 65534 ]
[ ! -e /var/run/docker.sock ]
[ ! -e /Users ]
[ -z "${LLM_API_KEY:-}" ]
if touch /escape 2>/dev/null; then exit 1; fi
printf '处理结果：'; cat data.txt | tr a-z A-Z
"""
    result = await runner.run(command, {"data.txt": "hello"})
    assert result["output"] == "处理结果：HELLO"
    assert result["exit_code"] == 0
    network_check = """import socket
try:
    socket.create_connection(('1.1.1.1', 443), timeout=0.2)
except OSError:
    pass
else:
    raise AssertionError('network available')
"""
    await runner.run("python3 -c " + shlex.quote(network_check), {})
    with pytest.raises(ValueError):
        await runner.run("exit 7", {})
    with pytest.raises(ExceptionGroup):
        await runner.run("yes x", {})
    runner.runner.timeout = 1
    with pytest.raises(TimeoutError):
        await runner.run("sleep 30", {})
    task = asyncio.create_task(ShellRunner(image).run("sleep 30", {}))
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
    assert process.returncode == 0 and stdout.strip() == b""


@pytest.mark.parametrize("failure", ["expired", "binding"])
async def test_shell_approval_rejects_expiry_and_checkpoint_mismatch(failure):
    runner = RecordingRunner()
    shell = ShellService(runner)
    service, _, _ = import_service(
        model=ShellModel(), extra_tools=[create_shell_tool(shell.execute)]
    )
    service.shell = shell
    async with AsyncClient(
        transport=ASGITransport(app=make_app(service)), base_url="http://test"
    ) as client:
        session = (await client.post("/api/v1/sessions", json={})).json()["session_id"]
        base = f"/api/v1/sessions/{session}"
        response = await client.post(base + "/messages", json={"message": "运行命令"})
        assert response.status_code == 202
        approval_id = response.json()["approval_id"]
        row = service.approvals.items[UUID(approval_id)]
        service.approvals.items[row.id] = (
            replace(row, expires_at=datetime.now(UTC) - timedelta(seconds=1))
            if failure == "expired"
            else replace(row, interrupt_id="forged")
        )
        response = await client.post(
            base + f"/approvals/{approval_id}/resume", json={"decision": "approve"}
        )
        assert response.status_code == (410 if failure == "expired" else 409)
        assert runner.calls == []


@pytest.mark.integration
@pytest.mark.parametrize("decision", ["approve", "reject", "expired"])
async def test_shell_postgres_pending_and_consumed_rebuild(decision):
    from test_session_postgres import cleanup, database
    from test_sessions import parse_events

    from app.repos.approval_repo import ApprovalRepo
    from app.repos.session_repo import SessionRepo

    runner = RecordingRunner()

    def rebuild(pool, saver):
        shell = ShellService(runner)
        service, _, _ = import_service(
            model=ShellModel(),
            extra_tools=[create_shell_tool(shell.execute)],
            connections=pool.connection,
            repo=SessionRepo(),
            approvals=ApprovalRepo(),
            saver=saver,
        )
        service.shell = shell
        return service

    async with database() as (pool, saver):
        service = rebuild(pool, saver)
        async with AsyncClient(
            transport=ASGITransport(app=make_app(service)), base_url="http://test"
        ) as client:
            sid = (await client.post("/api/v1/sessions", json={})).json()["session_id"]
            base = f"/api/v1/sessions/{sid}"
            response = await client.post(base + "/messages", json={"message": "运行命令"})
            assert response.status_code == 202, response.text
            aid = response.json()["approval_id"]
            assert runner.calls == []
            assert (await client.get(base + "/messages")).json()["messages"] == []
        if decision == "expired":
            async with pool.connection() as conn:
                await conn.execute(
                    "UPDATE knowledge_approvals SET created_at=now()-interval '16 minutes', "
                    "expires_at=now()-interval '1 minute' "
                    "WHERE id=%s",
                    (UUID(aid),),
                )

    # 先销毁原连接池和图，再从真实 checkpoint 恢复；不共享内存 saver。
    async with database() as (pool, saver):
        service = rebuild(pool, saver)
        await service.recover()
        async with AsyncClient(
            transport=ASGITransport(app=make_app(service)), base_url="http://test"
        ) as client:
            approval = await client.get(base + f"/approvals/{aid}")
            assert approval.status_code == 200
            assert "printf secret-result" in approval.text
            response = await client.post(
                base + f"/approvals/{aid}/resume/stream",
                json={"decision": "reject" if decision == "reject" else "approve"},
            )
            if decision == "expired":
                assert response.status_code == 410, response.text
            else:
                assert parse_events(response.text)[-1][0] == "done", response.text
                assert "secret-result" not in response.text
        assert len(runner.calls) == (1 if decision == "approve" else 0)

    # 决定消费后再次重建，重复 HTTP 决定不得重放工具副作用。
    async with database() as (pool, saver):
        service = rebuild(pool, saver)
        await service.recover()
        try:
            async with AsyncClient(
                transport=ASGITransport(app=make_app(service)), base_url="http://test"
            ) as client:
                response = await client.post(
                    base + f"/approvals/{aid}/resume", json={"decision": "approve"}
                )
                assert response.status_code == (410 if decision == "expired" else 409)
                history = (await client.get(base + "/messages")).json()["messages"]
                assert len(history) == (0 if decision == "expired" else 2)
                assert len(runner.calls) == (1 if decision == "approve" else 0)
        finally:
            await cleanup(pool, saver, [UUID(sid)])

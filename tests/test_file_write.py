"""隔离文件写工具的真实图与 HTTP 审批验收。"""

import json
from hashlib import sha256
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessageChunk, ToolMessage
from langchain_core.outputs import ChatGenerationChunk
from test_approvals import ImportModel, import_service
from test_sessions import make_app

from app.agent.tools.file_write import create_file_write_tool
from app.models.approval import FileWrite
from app.repos.file_repo import FileRepo
from app.services.file_service import FileService


class WriteModel(ImportModel):
    target: str = "unused"

    async def _astream(self, messages, **kwargs):
        if isinstance(messages[-1], ToolMessage):
            yield ChatGenerationChunk(message=AIMessageChunk(content="处理完成"))
        else:
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="申请写入",
                    tool_call_chunks=[
                        {
                            "id": str(uuid4()),
                            "index": 0,
                            "name": "write_sandbox_file",
                            "args": json.dumps(
                                {"proposal": {"path": "report.txt", "content": "保密正文"}}
                            ),
                        }
                    ],
                )
            )


@pytest.mark.asyncio
@pytest.mark.parametrize("decision", ["approve", "reject"])
async def test_http_file_approval(tmp_path, decision):
    files = FileService(FileRepo(tmp_path))
    service, _, _ = import_service(
        model=WriteModel(), extra_tools=[create_file_write_tool(files.write)]
    )
    service.files = files
    async with AsyncClient(
        transport=ASGITransport(app=make_app(service)), base_url="http://test"
    ) as client:
        session = (await client.post("/api/v1/sessions", json={})).json()["session_id"]
        base = f"/api/v1/sessions/{session}"
        response = await client.post(base + "/messages", json={"message": "保存报告"})
        assert response.status_code == 202, response.text
        approval_id = response.json()["approval_id"]
        assert not list(tmp_path.rglob("report.txt"))
        approval = (await client.get(base + f"/approvals/{approval_id}")).json()
        assert "保密正文" in json.dumps(approval, ensure_ascii=False)
        response = await client.post(
            base + f"/approvals/{approval_id}/resume", json={"decision": decision}
        )
        assert response.status_code == 200, response.text
        outputs = list(tmp_path.rglob("report.txt"))
        assert len(outputs) == (1 if decision == "approve" else 0)
        if outputs:
            assert outputs[0].read_text() == "保密正文"
        repeat = await client.post(
            base + f"/approvals/{approval_id}/resume", json={"decision": decision}
        )
        assert repeat.status_code == 409


@pytest.mark.asyncio
async def test_file_boundaries_and_precondition(tmp_path):
    files = FileService(FileRepo(tmp_path))
    alice, bob = uuid4(), uuid4()
    for name in ["../escape", "/tmp/x", ".env", "a/b", "a\\b", "id_rsa", "secret.key"]:
        with pytest.raises(ValueError):
            await files.write(FileWrite(path=name, content="x"), owner_id=alice)
    result = await files.write(FileWrite(path="a.txt", content="原文"), owner_id=alice)
    assert result["sha256"] == sha256("原文".encode()).hexdigest()
    assert (await files.read("a.txt", owner_id=alice))["content"] == "原文"
    assert (await files.read("a.txt", owner_id=bob))["exists"] is False
    with pytest.raises(ValueError):
        await files.write(FileWrite(path="a.txt", content="误覆盖"), owner_id=alice)
    await files.write(
        FileWrite(path="a.txt", content="追加", mode="append", expected_sha256=result["sha256"]),
        owner_id=alice,
    )
    await files.write(FileWrite(path="a.txt", content="隔离"), owner_id=bob)
    assert (tmp_path / str(alice) / "a.txt").read_text() == "原文追加"
    assert (tmp_path / str(bob) / "a.txt").read_text() == "隔离"
    (tmp_path / str(alice) / "link.txt").symlink_to(tmp_path / str(bob) / "a.txt")
    with pytest.raises(OSError):
        await files.write(FileWrite(path="link.txt", content="越界"), owner_id=alice)
    with pytest.raises(ValueError):
        await files.write(FileWrite(path="big.txt", content="x" * 20001), owner_id=alice)


@pytest.mark.asyncio
async def test_live_file_sse_and_restart(tmp_path):
    from test_sessions import live_client, parse_events

    files = FileService(FileRepo(tmp_path))
    service, model, saver = import_service(
        model=WriteModel(), extra_tools=[create_file_write_tool(files.write)]
    )
    service.files = files
    async with live_client(make_app(service)) as client:
        session = (await client.post("/api/v1/sessions", json={})).json()["session_id"]
        base = f"/api/v1/sessions/{session}"
        response = await client.post(base + "/messages/stream", json={"message": "保存报告"})
        events = parse_events(response.text)
        assert events[-1][0] == "interrupt"
        assert "保密正文" not in response.text
        approval_id = events[-1][1]["approval_id"]
    # 复用持久化替身，重建服务与图；验证新 action 能从快照恢复。
    service2, _, _ = import_service(
        model=model,
        saver=saver,
        repo=service.repo,
        approvals=service.approvals,
        extra_tools=[create_file_write_tool(files.write)],
    )
    service2.files = FileService(FileRepo(tmp_path))
    async with live_client(make_app(service2)) as client:
        response = await client.post(
            base + f"/approvals/{approval_id}/resume/stream", json={"decision": "approve"}
        )
        events = parse_events(response.text)
        assert events[-1][0] == "done", response.text
        assert "保密正文" not in response.text
    assert len(list(tmp_path.rglob("report.txt"))) == 1

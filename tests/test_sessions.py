"""脚本化模型驱动真实 Agent 图与 HTTP；内存 Repo 仅为默认离线存储替身。"""

import asyncio
import json
import socket
from contextlib import asynccontextmanager
from dataclasses import replace
from uuid import uuid4

import pytest
import uvicorn
from auth_helpers import TEST_OWNER, authorize_test_app
from httpx import ASGITransport, AsyncClient
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessageChunk, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGenerationChunk
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import Field

from app.agent.factory import build_agent
from app.agent.runtime import AgentRuntime
from app.agent.tools.files import FileToolError, WorkspaceFiles, create_file_tools
from app.core.config import Settings
from app.core.dependencies import get_session_service
from app.main import create_app
from app.models.session import PublicMessage, Session
from app.services.session_service import SessionService


class ScriptModel(BaseChatModel):
    release: asyncio.Event = Field(default_factory=asyncio.Event)
    cancelled: asyncio.Event = Field(default_factory=asyncio.Event)
    limit: bool = False

    @property
    def _llm_type(self):
        return "scripted-test"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, **kwargs):
        raise NotImplementedError

    async def _astream(self, messages, **kwargs):
        command = next(m.content for m in reversed(messages) if isinstance(m, HumanMessage))
        if (
            command in {"tool", "denied"}
            and not isinstance(messages[-1], ToolMessage)
            or self.limit
        ):
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="中间预览",
                    tool_call_chunks=[
                        {
                            "id": str(uuid4()),
                            "name": "read_file",
                            "args": json.dumps(
                                {"path": ".env" if command == "denied" else "hello.txt"}
                            ),
                            "index": 0,
                        }
                    ],
                )
            )
            return
        try:
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content=[
                        {"type": "reasoning", "reasoning": "HIDDEN_REASONING"},
                        {"type": "text", "text": "你好\n"},
                    ]
                )
            )
            if command in {"wait", "timeout"}:
                await self.release.wait()
            if command == "fail":
                raise RuntimeError("SECRET_MODEL_CREDENTIAL")
            history_count = sum(isinstance(m, HumanMessage) for m in messages)
            yield ChatGenerationChunk(message=AIMessageChunk(content=f"第{history_count}轮"))
        finally:
            self.cancelled.set()


class MemoryRepo:
    def __init__(self):
        self.sessions = {}
        self.turns = {}

    @asynccontextmanager
    async def connection(self):
        yield self

    def transaction(self):
        return self.connection()

    async def create(self, conn, id, thread, knowledge_base_ids=(), *, owner_id):
        self.sessions[id] = Session(id, thread, "active", knowledge_base_ids, owner_id)

    async def get(self, conn, id):
        return self.sessions.get(id)

    async def stats(self, conn, id):
        turns = [t for t in self.turns.values() if t["session_id"] == id]
        return {"count": len(turns), "running": any(t["status"] == "running" for t in turns)}

    async def start(self, conn, id, session_id, turn_no, message):
        self.turns[id] = dict(session_id=session_id, status="running", message=message)

    async def complete(self, conn, id, answer, citations):
        self.turns[id].update(status="completed", answer=answer, citations=citations)

    async def turn_status(self, conn, id, status):
        self.turns[id]["status"] = status

    async def touch(self, conn, id, status):
        self.sessions[id] = replace(self.sessions[id], status=status)

    async def fail(self, conn, id, code):
        for turn in self.turns.values():
            if turn["session_id"] == id and turn["status"] in {"running", "awaiting_approval"}:
                turn.update(status="failed", code=code)

    async def running_sessions(self, conn):
        return [t["session_id"] for t in self.turns.values() if t["status"] == "running"]

    async def history(self, conn, id):
        return [
            m
            for t in self.turns.values()
            if t["session_id"] == id and t["status"] == "completed"
            for m in [
                PublicMessage("user", t["message"]),
                PublicMessage("assistant", t["answer"], tuple(t["citations"])),
            ]
        ]


def make_service(tmp_path, *, repo=None, connections=None, saver=None, model=None, **kwargs):
    (tmp_path / "hello.txt").write_text("SECRET_TOOL_FULL_TEXT", encoding="utf-8")
    repo = repo if repo is not None else MemoryRepo()
    model = model if model is not None else ScriptModel()
    tools = create_file_tools(tmp_path, ("credentials",))
    graph = build_agent(
        model,
        tools,
        saver if saver is not None else InMemorySaver(),
        model_limit=2 if model.limit else 20,
    )
    service = SessionService(
        connections or repo.connection, repo, AgentRuntime(graph, {t.name for t in tools}), **kwargs
    )
    return service, model


def make_app(service):
    app = create_app(Settings(_env_file=None))
    authorize_test_app(app)
    app.dependency_overrides[get_session_service] = lambda: service
    return app


def parse_events(text):
    result = []
    for frame in text.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in frame.splitlines() if ": " in line)
        if "event" in fields:
            result.append((fields["event"], json.loads(fields["data"])))
    return result


async def test_http_rounds_isolation_validation_and_tools(tmp_path):
    service, _ = make_service(tmp_path)
    async with AsyncClient(
        transport=ASGITransport(app=make_app(service)), base_url="http://test"
    ) as c:
        assert (await c.post("/api/v1/sessions", json={"thread_id": "bad"})).status_code == 422
        id = (await c.post("/api/v1/sessions", json={})).json()["session_id"]
        url = f"/api/v1/sessions/{id}/messages"
        for body in [
            {},
            {"message": " "},
            {"message": "x" * 20001},
            {"message": "ok", "history": []},
        ]:
            assert (await c.post(url, json=body)).status_code == 422
        assert (await c.post(url, json={"message": "hi"})).json()["answer"] == "你好\n第1轮"
        response = await c.post(url + "/stream", json={"message": "tool"})
        events = parse_events(response.text)
        assert [e[0] for e in events][0] == "start"
        assert [e[0] for e in events][-1] == "done"
        assert [e[1]["status"] for e in events if e[0] == "tool"] == ["started", "completed"]
        assert events[-1][1]["answer"] == "你好\n第2轮"
        assert "中间预览" not in events[-1][1]["answer"]
        assert "HIDDEN_REASONING" not in response.text
        assert "SECRET_TOOL_FULL_TEXT" not in response.text
        assert '"path"' not in response.text
        history = (await c.get(url)).json()["messages"]
        assert [m["role"] for m in history] == ["user", "assistant"] * 2
        assert history[-1]["content"] == events[-1][1]["answer"]
        other = (await c.post("/api/v1/sessions", json={})).json()["session_id"]
        answer = await c.post(f"/api/v1/sessions/{other}/messages", json={"message": "hi"})
        assert answer.json()["answer"] == "你好\n第1轮"
        assert (await c.get(f"/api/v1/sessions/{uuid4()}/messages")).status_code == 404
        assert (
            await c.post(f"/api/v1/sessions/{uuid4()}/messages/stream", json={"message": "x"})
        ).status_code == 404
        schema = (await c.get("/openapi.json")).json()
        stream = schema["paths"]["/api/v1/sessions/{session_id}/messages/stream"]["post"]
        assert "text/event-stream" in stream["responses"]["200"]["content"]


@pytest.mark.parametrize(
    "command,code", [("fail", "internal_error"), ("timeout", "execution_timeout")]
)
async def test_stream_failure_and_recovery_block(tmp_path, command, code):
    service, _ = make_service(tmp_path, timeout=0.1)
    async with AsyncClient(
        transport=ASGITransport(app=make_app(service)), base_url="http://test"
    ) as c:
        id = (await c.post("/api/v1/sessions", json={})).json()["session_id"]
        url = f"/api/v1/sessions/{id}/messages"
        response = await c.post(url + "/stream", json={"message": command})
        events = parse_events(response.text)
        assert [e[0] for e in events] == ["start", "delta", "error"]
        assert events[-1][1]["detail"]["code"] == code
        assert "SECRET" not in response.text
        assert (await c.get(url)).json()["messages"] == []
        assert (await c.post(url + "/stream", json={"message": "hi"})).status_code == 409
        assert not service.busy


async def test_official_model_budget_is_not_graph_steps(tmp_path):
    service, _ = make_service(tmp_path, model=ScriptModel(limit=True))
    async with AsyncClient(
        transport=ASGITransport(app=make_app(service)), base_url="http://test"
    ) as c:
        id = await service.create(owner_id=TEST_OWNER)
        response = await c.post(f"/api/v1/sessions/{id}/messages", json={"message": "loop"})
        assert response.status_code == 429
        assert response.json()["detail"]["code"] == "budget_exceeded"
        state = await service.agent.graph.aget_state(
            {"configurable": {"thread_id": service.repo.sessions[id].thread_id}}
        )
        assert len([m for m in state.values["messages"] if m.type == "ai"]) == 2
        assert not service.busy


@asynccontextmanager
async def live_client(app):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
    task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        for _ in range(100):
            if server.started:
                break
            await asyncio.sleep(0.01)
        assert server.started
        async with AsyncClient(
            base_url=f"http://127.0.0.1:{sock.getsockname()[1]}", timeout=5
        ) as c:
            yield c
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 5)
        sock.close()


async def read_event(lines):
    frame = []
    while True:
        line = await anext(lines)
        if not line and frame:
            return parse_events("\n".join(frame))[0]
        frame.append(line)


async def test_live_stream_arrival_concurrency_disconnect(tmp_path):
    service, model = make_service(tmp_path)
    id = await service.create(owner_id=TEST_OWNER)
    url = f"/api/v1/sessions/{id}/messages"
    async with live_client(make_app(service)) as c:
        async with c.stream("POST", url + "/stream", json={"message": "wait"}) as response:
            assert response.headers["cache-control"] == "no-cache"
            assert response.headers["x-accel-buffering"] == "no"
            lines = response.aiter_lines()
            assert (await read_event(lines))[0] == "start"
            assert (await asyncio.wait_for(read_event(lines), 2))[0] == "delta"
            assert not model.release.is_set()  # 首段在模型完成前到达。
            assert (await c.post(url, json={"message": "other"})).status_code == 409
        await asyncio.wait_for(model.cancelled.wait(), 2)
        for _ in range(100):
            if not service.busy:
                break
            await asyncio.sleep(0.01)
        assert not service.busy
        assert (await c.get(url)).json()["messages"] == []
        assert (await c.post(url, json={"message": "again"})).status_code == 409


def test_file_permissions_and_output_limits(tmp_path):
    files = WorkspaceFiles(tmp_path, ("credentials",))
    (tmp_path / "ok.txt").write_text("你好")
    (tmp_path / "nested").mkdir()
    (tmp_path / "nested" / ".env.test").write_text("SECRET")
    (tmp_path / "credentials").mkdir()
    (tmp_path / "credentials" / "token.txt").write_text("SECRET")
    (tmp_path / "link.txt").symlink_to(tmp_path / "ok.txt")
    (tmp_path / "key.pem").write_text("SECRET")
    (tmp_path / ".ENV").write_text("SECRET")
    (tmp_path / "ID_ECDSA").write_text("SECRET")
    (tmp_path / "big.txt").write_text("x" * 20001)
    assert files.read("ok.txt") == "你好"
    for path in [
        "../ok.txt",
        str(tmp_path / "ok.txt"),
        "nested/.env.test",
        "key.pem",
        ".ENV",
        "ID_ECDSA",
        "credentials/token.txt",
        "link.txt",
        "big.txt",
    ]:
        with pytest.raises(FileToolError):
            files.read(path)
    assert files.glob("*") == "big.txt\nok.txt"


async def test_missing_config_turn_limit_and_checkpoint_failure(tmp_path):
    from psycopg import OperationalError

    class BrokenSaver(InMemorySaver):
        async def aput(self, *args, **kwargs):
            raise OperationalError("SECRET_CHECKPOINT_CONNECTION")

    service, _ = make_service(tmp_path, saver=BrokenSaver())
    async with AsyncClient(
        transport=ASGITransport(app=make_app(service)), base_url="http://test"
    ) as c:
        id = await service.create(owner_id=TEST_OWNER)
        response = await c.post(f"/api/v1/sessions/{id}/messages/stream", json={"message": "hi"})
        events = parse_events(response.text)
        assert events[-1][0] == "error"
        assert events[-1][1]["detail"]["code"] == "storage_unavailable"
        assert "done" not in [kind for kind, _ in events]
        assert "SECRET" not in response.text
        assert await service.history(id, owner_id=TEST_OWNER) == []
        assert not service.busy
        service, _ = make_service(tmp_path)
    async with AsyncClient(
        transport=ASGITransport(app=make_app(service)), base_url="http://test"
    ) as c:
        id = await service.create(owner_id=TEST_OWNER)
        for n in range(50):
            await service.repo.start(service.repo, uuid4(), id, n + 1, "hi")
        # 轮数先于模型执行预检；使用 completed 数据代表 50 个成功轮次。
        for row in service.repo.turns.values():
            row.update(status="completed", answer="ok")
        response = await c.post(f"/api/v1/sessions/{id}/messages/stream", json={"message": "hi"})
        assert response.status_code == 429
        service.agent = None
        id = await service.create(owner_id=TEST_OWNER)
        response = await c.post(f"/api/v1/sessions/{id}/messages/stream", json={"message": "hi"})
        assert response.status_code == 503
    app = create_app(Settings(_env_file=None))
    authorize_test_app(app)
    app.dependency_overrides[get_session_service] = lambda: SessionService(None, MemoryRepo(), None)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        assert (await c.post("/api/v1/sessions", json={})).status_code == 503


async def test_done_send_failure_keeps_completed_history(tmp_path):
    service, _ = make_service(tmp_path)
    id = await service.create(owner_id=TEST_OWNER)
    app = make_app(service)
    consumed = False
    done_attempted = False

    async def receive():
        nonlocal consumed
        if not consumed:
            consumed = True
            return {"type": "http.request", "body": b'{"message":"hi"}', "more_body": False}
        await asyncio.Event().wait()

    async def send(message):
        nonlocal done_attempted
        if message["type"] == "http.response.body" and b"event: done\n" in message["body"]:
            done_attempted = True
            assert (
                len(await service.history(id, owner_id=TEST_OWNER)) == 2
            )  # 发送 done 前已提交公开结果。
            raise OSError("connection lost after commit")

    from starlette.requests import ClientDisconnect

    with pytest.RaisesGroup(ClientDisconnect):
        await app(
            {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.4"},
                "http_version": "1.1",
                "method": "POST",
                "scheme": "http",
                "query_string": b"",
                "path": f"/api/v1/sessions/{id}/messages/stream",
                "root_path": "",
                "headers": [(b"content-type", b"application/json")],
                "client": ("127.0.0.1", 12345),
                "server": ("127.0.0.1", 8000),
            },
            receive,
            send,
        )
    assert done_attempted
    assert len(await service.history(id, owner_id=TEST_OWNER)) == 2
    assert service.repo.sessions[id].status == "active"
    assert not service.busy


@pytest.mark.parametrize(
    "command,terminal", [("tool", "done"), ("fail", "error"), ("timeout", "error")]
)
async def test_live_stream_tools_and_error_framing(tmp_path, command, terminal):
    service, _ = make_service(tmp_path, timeout=0.2 if command == "timeout" else 120)
    id = await service.create(owner_id=TEST_OWNER)
    async with live_client(make_app(service)) as c:
        async with c.stream(
            "POST", f"/api/v1/sessions/{id}/messages/stream", json={"message": command}
        ) as response:
            text = "".join([part async for part in response.aiter_text()])
    events = parse_events(text)
    assert events[0][0] == "start"
    assert events[-1][0] == terminal
    assert sum(kind in {"done", "error"} for kind, _ in events) == 1
    assert "SECRET" not in text and "HIDDEN_REASONING" not in text
    if terminal == "done":
        assert events[-1][1]["answer"] == "你好\n第1轮"
        assert [payload["status"] for kind, payload in events if kind == "tool"] == [
            "started",
            "completed",
        ]
        assert len(await service.history(id, owner_id=TEST_OWNER)) == 2
    else:
        assert await service.history(id, owner_id=TEST_OWNER) == []
    assert not service.busy


async def test_denied_file_tool_fails_turn(tmp_path):
    service, _ = make_service(tmp_path)
    async with AsyncClient(
        transport=ASGITransport(app=make_app(service)), base_url="http://test"
    ) as c:
        id = await service.create(owner_id=TEST_OWNER)
        response = await c.post(
            f"/api/v1/sessions/{id}/messages/stream", json={"message": "denied"}
        )
        events = parse_events(response.text)
        assert events[-1][0] == "error"
        assert events[-1][1]["detail"]["code"] == "tool_failed"
        assert "done" not in [kind for kind, _ in events]
        assert await service.history(id, owner_id=TEST_OWNER) == []
        assert not service.busy

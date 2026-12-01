"""M5：技能按需加载、官方压缩、公开历史与失败边界。"""

import asyncio
import json
from uuid import UUID, uuid4

import pytest
from auth_helpers import TEST_OWNER, authorize_test_app
from httpx import ASGITransport, AsyncClient
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import Field
from test_sessions import MemoryRepo, live_client, make_app, parse_events

from app.agent.factory import build_agent
from app.agent.runtime import AgentRuntime
from app.agent.skills import create_skill_tools, discover_skills
from app.agent.tools.files import FileToolError
from app.services.session_service import SessionService


def write_skill(
    root, name="report", body="SECRET_SKILL_BODY：回答须使用中文并保留项目代号 ORCHID。"
):
    directory = root / name
    directory.mkdir(parents=True)
    (directory / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: 中文报告格式\n---\n{body}", encoding="utf-8"
    )


class ContextModel(BaseChatModel):
    seen: list = Field(default_factory=list)
    summaries: list = Field(default_factory=list)
    summary_failure: str = ""
    summary_started: asyncio.Event = Field(default_factory=asyncio.Event)
    summary_cancelled: asyncio.Event = Field(default_factory=asyncio.Event)

    @property
    def _llm_type(self):
        return "scripted-context"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, **kwargs):
        raise NotImplementedError

    async def _agenerate(self, messages, **kwargs):
        self.summaries.append(messages)
        self.summary_started.set()
        assert "压缩以下对话" in messages[0].content
        if self.summary_failure == "error":
            raise RuntimeError("SECRET_SUMMARY_ERROR")
        if self.summary_failure == "wait":
            try:
                await asyncio.Event().wait()
            finally:
                self.summary_cancelled.set()
        text = (
            "" if self.summary_failure == "empty" else "SECRET_SUMMARY：用户要求中文，代号 ORCHID。"
        )
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text))])

    async def _astream(self, messages, **kwargs):
        self.seen.append(messages)
        command = next(m.content for m in reversed(messages) if isinstance(m, HumanMessage))
        if command in {"skill", "escape"} and not isinstance(messages[-1], ToolMessage):
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="正在加载",
                    tool_call_chunks=[
                        {
                            "id": str(uuid4()),
                            "name": "load_skill",
                            "index": 0,
                            "args": json.dumps(
                                {"name": "../secret" if command == "escape" else "report"}
                            ),
                        }
                    ],
                )
            )
            return
        if command == "recall":
            assert "ORCHID" in str(messages)
            assert "SECRET_SUMMARY" in str(messages)
        text = (
            "已加载中文技能，代号 ORCHID。"
            if isinstance(messages[-1], ToolMessage)
            else "中文回答 ORCHID。"
        )
        yield ChatGenerationChunk(message=AIMessageChunk(content=text))


def service_for(
    tmp_path, *, model=None, saver=None, repo=None, connections=None, trigger=8000, keep=2, limit=20
):
    skills = discover_skills(tmp_path)
    tools = create_skill_tools(skills)
    model = model or ContextModel()
    saver = saver or InMemorySaver()
    repo = repo or MemoryRepo()
    graph = build_agent(
        model,
        tools,
        saver,
        skills=skills,
        summary_trigger_tokens=trigger,
        summary_keep_messages=keep,
        model_limit=limit,
    )
    service = SessionService(
        connections or repo.connection, repo, AgentRuntime(graph, {t.name for t in tools})
    )
    return service, model, saver


async def test_skill_http_progressive_loading_and_escape(tmp_path):
    write_skill(tmp_path)
    service, model, _ = service_for(tmp_path)
    async with AsyncClient(
        transport=ASGITransport(app=make_app(service)), base_url="http://test"
    ) as client:
        id = (await client.post("/api/v1/sessions", json={})).json()["session_id"]
        url = f"/api/v1/sessions/{id}/messages"
        result = await client.post(url, json={"message": "skill"})
        assert result.status_code == 200, result.text
        assert "ORCHID" in result.json()["answer"]
        assert "report: 中文报告格式" in model.seen[0][0].content
        assert "SECRET_SKILL_BODY" not in str(model.seen[0])
        assert "SECRET_SKILL_BODY" in str(model.seen[1])
        assert "SECRET_SKILL_BODY" not in (await client.get(url)).text
        id = (await client.post("/api/v1/sessions", json={})).json()["session_id"]
        result = await client.post(f"/api/v1/sessions/{id}/messages", json={"message": "escape"})
        assert result.status_code == 502
        assert result.json()["detail"]["code"] == "upstream_failed"
        assert await service.history(UUID(id), owner_id=TEST_OWNER) == []


@pytest.mark.parametrize("case", ["symlink", "file_link", "mismatch", "invalid_yaml", "overflow"])
def test_skill_directory_rejections(tmp_path, case):
    write_skill(tmp_path)
    file = tmp_path / "report" / "SKILL.md"
    if case == "symlink":
        (tmp_path / "linked").symlink_to(tmp_path / "report", target_is_directory=True)
    elif case == "file_link":
        file.rename(tmp_path / "original")
        file.symlink_to(tmp_path / "original")
    elif case == "mismatch":
        file.write_text("---\nname: other\ndescription: test\n---\nbody")
    elif case == "invalid_yaml":
        file.write_text("---\nname: [\n---\nbody")
    else:
        file.write_text("x" * 20001)
    import yaml

    with pytest.raises((ValueError, FileToolError, yaml.YAMLError)):
        discover_skills(tmp_path)


async def test_summary_http_history_checkpoint_rebuild_and_isolation(tmp_path):
    service, model, saver = service_for(tmp_path, trigger=300)
    id = await service.create(owner_id=TEST_OWNER)
    app = make_app(service)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        url = f"/api/v1/sessions/{id}/messages"
        first = "请记住中文和 ORCHID。" + "背景资料。" * 600
        assert (await client.post(url, json={"message": first})).status_code == 200
        before = (await client.get(url)).json()["messages"]
        result = await client.post(url, json={"message": "recall"})
        assert result.status_code == 200, result.text
        assert len(model.summaries) == 1
        assert "ORCHID" in model.summaries[0][0].content
        after = (await client.get(url)).json()["messages"]
        assert after[:2] == before and len(after) == 4
        assert "SECRET_SUMMARY" not in str(after)
    # 新图继续使用同一 saver；与公开历史分别验证。
    rebuilt, model2, _ = service_for(tmp_path, saver=saver, repo=service.repo, trigger=300)
    async with rebuilt.prepare(id, "recall", owner_id=TEST_OWNER) as turn:
        assert [e async for e in rebuilt.execute(turn)][-1].kind == "result"
    assert "SECRET_SUMMARY" in str(model2.seen[-1])
    other = await rebuilt.create(owner_id=TEST_OWNER)
    async with rebuilt.prepare(other, "hello", owner_id=TEST_OWNER) as turn:
        assert [e async for e in rebuilt.execute(turn)][-1].kind == "result"
    assert "SECRET_SUMMARY" not in str(model2.seen[-1])
    assert len(await rebuilt.history(id, owner_id=TEST_OWNER)) == 6


async def test_summary_keeps_tool_pairs_and_shared_budget(tmp_path):
    write_skill(tmp_path, body="技能说明。" * 600)
    service, model, _ = service_for(tmp_path, trigger=300, keep=2)
    id = await service.create(owner_id=TEST_OWNER)
    async with service.prepare(id, "skill", owner_id=TEST_OWNER) as turn:
        events = [e async for e in service.execute(turn)]
    assert events[-1].kind == "result" and model.summaries
    messages = model.seen[-1]
    for i, message in enumerate(messages):
        if isinstance(message, ToolMessage):
            assert any(call["id"] == message.tool_call_id for call in messages[i - 1].tool_calls)
    # 工具后的摘要调用和普通回答共用预算；两次预算不足以完成本轮。
    service, model, _ = service_for(tmp_path, trigger=300, keep=2, limit=2)
    id = await service.create(owner_id=TEST_OWNER)
    async with AsyncClient(
        transport=ASGITransport(app=make_app(service)), base_url="http://test"
    ) as client:
        result = await client.post(f"/api/v1/sessions/{id}/messages", json={"message": "skill"})
    assert result.status_code == 429
    assert result.json()["detail"]["code"] == "budget_exceeded"
    assert len(model.summaries) == 1 and len(model.seen) == 1
    assert await service.history(id, owner_id=TEST_OWNER) == []


@pytest.mark.parametrize("failure", ["", "error", "empty"])
async def test_live_summary_and_skill_sse_privacy(tmp_path, failure):
    write_skill(tmp_path)
    model = ContextModel(summary_failure=failure)
    service, _, _ = service_for(tmp_path, model=model, trigger=300)
    id = await service.create(owner_id=TEST_OWNER)
    async with service.prepare(id, "背景 ORCHID。" * 600, owner_id=TEST_OWNER) as turn:
        _ = [e async for e in service.execute(turn)]
    async with live_client(make_app(service)) as client:
        response = await client.post(
            f"/api/v1/sessions/{id}/messages/stream", json={"message": "skill"}
        )
    events = parse_events(response.text)
    assert events[-1][0] == ("error" if failure else "done")
    assert sum(kind in {"done", "error"} for kind, _ in events) == 1
    assert all(
        secret not in response.text
        for secret in ["SECRET_SUMMARY", "SECRET_SKILL_BODY", "SECRET_SUMMARY_ERROR"]
    )
    if not failure:
        assert [e[1]["status"] for e in events if e[0] == "tool"] == ["started", "completed"]
    assert len(await service.history(id, owner_id=TEST_OWNER)) == (2 if failure else 4)
    assert len(model.summaries) == 1


async def test_summary_cancellation_releases_session(tmp_path):
    model = ContextModel(summary_failure="wait")
    service, _, _ = service_for(tmp_path, model=model, trigger=300)
    id = await service.create(owner_id=TEST_OWNER)
    async with service.prepare(id, "背景 ORCHID。" * 600, owner_id=TEST_OWNER) as turn:
        _ = [e async for e in service.execute(turn)]

    async def execute():
        async with service.prepare(id, "recall", owner_id=TEST_OWNER) as turn:
            _ = [e async for e in service.execute(turn)]

    task = asyncio.create_task(execute())
    await asyncio.wait_for(model.summary_started.wait(), 3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.wait_for(model.summary_cancelled.wait(), 3)
    assert not service.busy and len(await service.history(id, owner_id=TEST_OWNER)) == 2


@pytest.mark.integration
async def test_summary_postgres_rebuild(tmp_path, monkeypatch):
    import os

    from test_session_postgres import cleanup, database

    from app.core.config import Settings
    from app.main import create_app
    from app.repos.session_repo import SessionRepo

    write_skill(tmp_path)
    async with database() as (pool, saver):
        service, model, _ = service_for(
            tmp_path, saver=saver, repo=SessionRepo(), connections=pool.connection, trigger=300
        )
        id = await service.create(owner_id=TEST_OWNER)
        try:
            for message in ["背景 ORCHID。" * 600, "skill"]:
                async with service.prepare(id, message, owner_id=TEST_OWNER) as turn:
                    _ = [e async for e in service.execute(turn)]
            assert model.summaries
            history = await service.history(id, owner_id=TEST_OWNER)
            model2 = ContextModel()
            monkeypatch.setattr("app.core.dependencies.create_chat_model", lambda _: model2)
            app = create_app(
                Settings(
                    _env_file=None,
                    database_url=os.environ["MYAGENT_TEST_DATABASE_URL"],
                    llm_base_url="http://localhost:1/v1",
                    llm_api_key="test",
                    llm_model="scripted",
                    runtime_skills_root=tmp_path,
                    summary_trigger_tokens=300,
                    summary_keep_messages=2,
                )
            )
            authorize_test_app(app)
            # 真实生命周期创建新连接池、saver、图，校验配置与技能装配。
            async with app.router.lifespan_context(app):
                rebuilt = app.state.session_service
                assert await rebuilt.history(id, owner_id=TEST_OWNER) == history
                async with AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:
                    result = await client.post(
                        f"/api/v1/sessions/{id}/messages", json={"message": "recall"}
                    )
                assert result.status_code == 200, result.text
                assert "SECRET_SUMMARY" in str(model2.seen[-1])
                assert "report: 中文报告格式" in model2.seen[-1][0].content
                assert len(await rebuilt.history(id, owner_id=TEST_OWNER)) == 6
        finally:
            await cleanup(pool, saver, [id])


async def test_summary_rag_current_evidence(tmp_path):
    from test_rag import KnowledgeStub, RagModel

    from app.agent.tools.knowledge import create_knowledge_tools

    class SummaryRagModel(RagModel):
        summaries: list = Field(default_factory=list)

        async def _agenerate(self, messages, **kwargs):
            self.summaries.append(messages)
            return ChatResult(
                generations=[
                    ChatGeneration(
                        message=AIMessage(content="上轮查询了接入文档；引用前必须重新检索。")
                    )
                ]
            )

    knowledge = KnowledgeStub()
    model = SummaryRagModel()
    tools = create_knowledge_tools(knowledge.search, knowledge.read_document)
    graph = build_agent(
        model, tools, InMemorySaver(), summary_trigger_tokens=1000, summary_keep_messages=2
    )
    repo = MemoryRepo()
    service = SessionService(
        repo.connection, repo, AgentRuntime(graph, {t.name for t in tools}), knowledge=knowledge
    )
    id = await service.create((knowledge.kb,), owner_id=TEST_OWNER)
    for message in ["接入背景。" * 1500, "read"]:
        async with service.prepare(id, message, owner_id=TEST_OWNER) as turn:
            result = [e async for e in service.execute(turn)][-1].data
    assert model.summaries
    assert result["citations"][0]["id"] == "2"
    assert result["citations"][0]["chunk_id"] == str(knowledge.other)
    assert (
        list((await service.history(id, owner_id=TEST_OWNER))[-1].citations) == result["citations"]
    )

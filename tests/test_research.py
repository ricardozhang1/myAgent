"""子 Agent 的真实图 HTTP 行为：隔离上下文、权限、引用和共享预算。"""

import json

import pytest
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessageChunk, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGenerationChunk
from langgraph.checkpoint.memory import InMemorySaver
from test_rag import KnowledgeStub, RagModel
from test_sessions import MemoryRepo, live_client, make_app, parse_events

from app.agent.factory import build_agent
from app.agent.runtime import AgentRuntime
from app.agent.tools.knowledge import create_knowledge_tools
from app.agent.tools.research import create_research_tool
from app.services.session_service import SessionService


class ResearchModel(RagModel):
    seen: list = []

    async def _astream(self, messages, **kwargs):
        self.seen.append(messages)
        if "只读知识研究员" in messages[0].content:
            async for chunk in super()._astream(messages, **kwargs):
                if chunk.message.content:
                    chunk.message.content = "PRIVATE_RESEARCH " + chunk.message.content
                yield chunk
            return
        human = next(
            i for i in range(len(messages) - 1, -1, -1) if isinstance(messages[i], HumanMessage)
        )
        outputs = [m for m in messages[human + 1 :] if isinstance(m, ToolMessage)]
        if not outputs:
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "name": "research_knowledge",
                            "args": json.dumps({"task": messages[human].content}),
                            "id": "delegate",
                            "index": 0,
                        }
                    ],
                )
            )
        else:
            yield ChatGenerationChunk(message=AIMessageChunk(content="整理结果 [1]。"))


def service_for(knowledge, model, limit=20):
    repo = MemoryRepo()
    tools = create_knowledge_tools(knowledge.search, knowledge.read_document)
    tools.append(create_research_tool(model, tools, model_limit=limit))
    graph = build_agent(model, tools, InMemorySaver(), model_limit=limit)
    return SessionService(
        repo.connection, repo, AgentRuntime(graph, {t.name for t in tools}), knowledge=knowledge
    )


async def test_research_live_sse_history_and_context():
    model = ResearchModel()
    knowledge = KnowledgeStub()
    async with live_client(make_app(service_for(knowledge, model))) as c:
        sid = (
            await c.post("/api/v1/sessions", json={"knowledge_base_ids": [str(knowledge.kb)]})
        ).json()["session_id"]
        url = f"/api/v1/sessions/{sid}/messages"
        response = await c.post(url + "/stream", json={"message": "search"})
        events = parse_events(response.text)
        assert events[-1][0] == "done", response.text
        assert events[-1][1]["citations"][0]["chunk_id"] == str(knowledge.chunk)
        assert "PRIVATE_RESEARCH" not in response.text
        assert [e[1]["status"] for e in events if e[0] == "tool"] == ["started", "completed"]
        assert (await c.get(url)).json()["messages"][-1]["content"] == "整理结果 [1]。"
        children = [ms for ms in model.seen if "只读知识研究员" in ms[0].content]
        assert children and len([m for m in children[0] if isinstance(m, HumanMessage)]) == 1
        assert knowledge.calls == [("search", knowledge.kb)]


@pytest.mark.parametrize(
    "command,limit,scope,code",
    [
        ("search", 2, True, "budget_exceeded"),
        ("search", 20, False, "upstream_failed"),
        ("escape", 20, True, "knowledge_base_not_found"),
        ("forged", 20, True, "upstream_failed"),
    ],
)
async def test_research_failure(command, limit, scope, code):
    knowledge = KnowledgeStub()
    model = ResearchModel(forbidden=str(knowledge.other))
    async with AsyncClient(
        transport=ASGITransport(app=make_app(service_for(knowledge, model, limit))),
        base_url="http://test",
    ) as c:
        sid = (
            await c.post(
                "/api/v1/sessions",
                json={"knowledge_base_ids": [str(knowledge.kb)] if scope else []},
            )
        ).json()["session_id"]
        url = f"/api/v1/sessions/{sid}/messages"
        result = await c.post(url, json={"message": command})
        assert result.status_code >= 400, result.text
        assert result.json()["detail"]["code"] == code, result.text
        assert (await c.get(url)).json()["messages"] == []


class WaitingModel(ResearchModel):
    started: object = None
    cancelled: object = None

    async def _astream(self, messages, **kwargs):
        import asyncio

        if "只读知识研究员" in messages[0].content:
            self.started.set()
            try:
                await asyncio.Event().wait()
            finally:
                self.cancelled.set()
        async for chunk in super()._astream(messages, **kwargs):
            yield chunk


@pytest.mark.parametrize("cancel", [True, False])
async def test_research_cancellation_and_timeout(cancel):
    import asyncio

    from auth_helpers import TEST_OWNER

    knowledge = KnowledgeStub()
    model = WaitingModel(started=asyncio.Event(), cancelled=asyncio.Event())
    service = service_for(knowledge, model)
    service.timeout = 2 if cancel else 0.1
    sid = await service.create((knowledge.kb,), owner_id=TEST_OWNER)

    async def execute():
        async with service.prepare(sid, "search", owner_id=TEST_OWNER) as turn:
            return [event async for event in service.execute(turn)]

    task = asyncio.create_task(execute())
    await asyncio.wait_for(model.started.wait(), 1)
    if cancel:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        from app.services.session_service import SessionError

        with pytest.raises(SessionError) as error:
            await task
        assert error.value.code == "execution_timeout"
    await asyncio.wait_for(model.cancelled.wait(), 1)
    assert not service.busy
    assert await service.history(sid, owner_id=TEST_OWNER) == []

"""M4：脚本模型驱动官方图，验证范围、补读、引用与公开事件。"""

import json
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

import pytest
from auth_helpers import TEST_OWNER
from httpx import ASGITransport, AsyncClient
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessageChunk, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGenerationChunk
from langgraph.checkpoint.memory import InMemorySaver
from test_sessions import MemoryRepo, live_client, make_app, parse_events

from app.agent.factory import build_agent
from app.agent.runtime import AgentRuntime
from app.agent.tools.knowledge import create_knowledge_tools
from app.models.knowledge import SearchResult
from app.repos.session_repo import SessionRepo
from app.services.knowledge_service import KnowledgeError
from app.services.session_service import SessionService


class KnowledgeStub:
    def __init__(self):
        self.kb = uuid4()
        self.doc = uuid4()
        self.chunk = uuid4()
        self.other = uuid4()
        self.calls = []

    @asynccontextmanager
    async def access(self, ids, *, owner_id):
        await self.validate_scope(ids, owner_id=owner_id)
        yield

    async def validate_scope(self, ids, *, owner_id):
        if any(id != self.kb for id in ids):
            raise KnowledgeError("knowledge_base_not_found", "知识库不存在。")
        return tuple((str(id), "接入文档") for id in ids)

    async def search(self, kb, query, top_k, scope=None, *, owner_id):
        if scope is not None and kb not in scope:
            raise KnowledgeError("knowledge_base_not_found", "范围越界。")
        self.calls.append(("search", kb))
        if query == "failure":
            raise KnowledgeError("storage_unavailable", "知识存储操作失败。")
        if query == "overflow":
            return [
                SearchResult(kb, self.doc, uuid4(), "文" * 800, "题" * 200, "源" * 200, 1)
                for _ in range(20)
            ]
        if query == "empty":
            return []
        return [SearchResult(kb, self.doc, self.chunk, "HTTP 接入。", "接入说明", "手册", 0.9)]

    async def read_document(self, kb, doc, chunk, scope=None, *, owner_id):
        if scope is not None and kb not in scope:
            raise KnowledgeError("knowledge_base_not_found", "范围越界。")
        self.calls.append(("read", kb))
        assert doc == self.doc and chunk == self.chunk
        return [
            SearchResult(kb, doc, chunk, "HTTP 接入。", "接入说明", "手册", 0),
            SearchResult(kb, doc, self.other, "部署前执行迁移。", "接入说明", "手册", 0),
        ]


class RagModel(BaseChatModel):
    forbidden: str = ""

    @property
    def _llm_type(self):
        return "scripted-rag"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, **kwargs):
        raise NotImplementedError

    async def _astream(self, messages, **kwargs):
        human = next(
            i for i in range(len(messages) - 1, -1, -1) if isinstance(messages[i], HumanMessage)
        )
        command = messages[human].content
        outputs = [m for m in messages[human + 1 :] if isinstance(m, ToolMessage)]
        system = messages[0].content
        # 允许范围从真实动态 prompt 获取，模型不能从 HTTP 任意指定。
        import re

        match = re.search(r"[0-9a-f]{8}-[0-9a-f-]{27,}", system)
        if command == "stale":
            text = "沿用历史 [1]"
        elif not outputs:
            args = {
                "knowledge_base_id": self.forbidden if command == "escape" else match[0],
                "query": command,
            }
            if command == "overflow":
                args["top_k"] = 20
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="正在查阅",
                    tool_call_chunks=[
                        {
                            "id": str(uuid4()),
                            "name": "search_knowledge",
                            "args": json.dumps(args),
                            "index": 0,
                        }
                    ],
                )
            )
            return
        elif command == "read" and len(outputs) == 1:
            row = json.loads(outputs[0].content)["results"][0]
            args = {key: row[key] for key in ("knowledge_base_id", "document_id", "chunk_id")}
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "id": str(uuid4()),
                            "name": "read_document",
                            "args": json.dumps(args),
                            "index": 0,
                        }
                    ],
                )
            )
            return
        elif command == "empty":
            text = "未找到相关证据，信息不足。"
        elif command == "forged":
            text = "伪造 [999]"
        elif command == "read":
            text = "HTTP 接入并先迁移 [2]。"
        else:
            text = "HTTP 接入 [1]。"
        yield ChatGenerationChunk(message=AIMessageChunk(content=text))


def rag_service(knowledge, *, repo=None, connections=None, saver=None, model=None):
    repo = repo or MemoryRepo()
    tools = create_knowledge_tools(knowledge.search, knowledge.read_document)
    graph = build_agent(model or RagModel(), tools, saver or InMemorySaver())
    return SessionService(
        connections or repo.connection,
        repo,
        AgentRuntime(graph, {t.name for t in tools}),
        knowledge=knowledge,
    )


async def test_rag_json_read_history_and_scope():
    knowledge = KnowledgeStub()
    service = rag_service(knowledge, model=RagModel(forbidden=str(uuid4())))
    async with AsyncClient(
        transport=ASGITransport(app=make_app(service)), base_url="http://test"
    ) as client:
        root = "/api/v1/sessions"
        assert (
            await client.post(root, json={"knowledge_base_ids": ["invalid"]})
        ).status_code == 422
        assert (
            await client.post(root, json={"knowledge_base_ids": [str(uuid4())]})
        ).status_code == 404
        response = await client.post(root, json={"knowledge_base_ids": [str(knowledge.kb)] * 2})
        assert response.status_code == 201, response.text
        id = UUID(response.json()["session_id"])
        assert service.repo.sessions[id].knowledge_base_ids == (knowledge.kb,)
        url = f"{root}/{id}/messages"
        result = await client.post(url, json={"message": "read"})
        assert result.status_code == 200, result.text
        citation = result.json()["citations"]
        assert citation == [
            {
                "id": "2",
                "knowledge_base_id": str(knowledge.kb),
                "document_id": str(knowledge.doc),
                "chunk_id": str(knowledge.other),
                "title": "接入说明",
                "source": "手册",
            }
        ]
        assert (await client.get(url)).json()["messages"][-1]["citations"] == citation
        # 新轮不能信任 checkpoint 中的历史证据编号。
        stale = await client.post(url, json={"message": "stale"})
        assert stale.status_code == 502
        assert stale.json()["detail"]["code"] == "invalid_citation"
        assert len((await client.get(url)).json()["messages"]) == 2
        id = (await client.post(root, json={"knowledge_base_ids": [str(knowledge.kb)]})).json()[
            "session_id"
        ]
        before = len(knowledge.calls)
        response = await client.post(f"{root}/{id}/messages", json={"message": "escape"})
        assert response.status_code == 404
        assert len(knowledge.calls) == before
        # 通用会话同样无法调用任意知识库。
        id = (await client.post(root, json={})).json()["session_id"]
        assert (
            await client.post(f"{root}/{id}/messages", json={"message": "escape"})
        ).status_code == 404
        assert len(knowledge.calls) == before


@pytest.mark.parametrize(
    "command,terminal,code",
    [
        ("search", "done", None),
        ("empty", "done", None),
        ("forged", "error", "invalid_citation"),
        ("failure", "error", "storage_unavailable"),
        ("overflow", "error", "upstream_failed"),
    ],
)
async def test_live_rag_sse(command, terminal, code):
    knowledge = KnowledgeStub()
    service = rag_service(knowledge)
    id = await service.create((knowledge.kb,), owner_id=TEST_OWNER)
    async with live_client(make_app(service)) as client:
        async with client.stream(
            "POST", f"/api/v1/sessions/{id}/messages/stream", json={"message": command}
        ) as response:
            frames = []
            async for line in response.aiter_lines():
                frames.append(line)
        text = "\n".join(frames)
        events = parse_events(text)
        assert events[-1][0] == terminal
        assert sum(e[0] in {"done", "error"} for e in events) == 1
        if terminal == "error" or command == "empty":
            assert "document_id" not in text
        assert "HTTP 接入。" not in text  # 原始工具全文不作为 SSE 事件返回。
        if code:
            assert events[-1][1]["detail"]["code"] == code
            assert await service.history(id, owner_id=TEST_OWNER) == []
        else:
            result = events[-1][1]
            assert bool(result["citations"]) == (command != "empty")
            assert (
                list((await service.history(id, owner_id=TEST_OWNER))[-1].citations)
                == result["citations"]
            )


@pytest.mark.integration
async def test_rag_real_storage_rebuild_and_deleted_document():
    from test_knowledge_storage import knowledge as real_knowledge
    from test_session_postgres import cleanup, database

    async with real_knowledge() as (knowledge, pool, _, kb_ids):
        kb = await knowledge.create("RAG验收", owner_id=TEST_OWNER)
        kb_ids.append(kb)
        doc = await knowledge.import_document(
            kb, "接入说明", "服务 HTTP 接入。" * 150, "手册", owner_id=TEST_OWNER
        )
        async with database() as (_, saver):
            service = rag_service(
                knowledge, repo=SessionRepo(), connections=pool.connection, saver=saver
            )
            id = await service.create((kb,), owner_id=TEST_OWNER)
            try:
                async with service.prepare(id, "read", owner_id=TEST_OWNER) as turn:
                    result = [event async for event in service.execute(turn)][-1].data
                assert result["citations"][0]["knowledge_base_id"] == str(kb)
                async with database() as (pool2, saver2):
                    rebuilt = rag_service(
                        knowledge, repo=SessionRepo(), connections=pool2.connection, saver=saver2
                    )
                    assert (
                        list((await rebuilt.history(id, owner_id=TEST_OWNER))[-1].citations)
                        == result["citations"]
                    )
                    async with pool2.connection() as conn:
                        assert (await rebuilt.repo.get(conn, id)).knowledge_base_ids == (kb,)
                    async with rebuilt.prepare(id, "search", owner_id=TEST_OWNER) as turn:
                        second = [event async for event in rebuilt.execute(turn)][-1].data
                    assert second["citations"]
                citation = result["citations"][0]
                other = await knowledge.create("其他知识库", owner_id=TEST_OWNER)
                kb_ids.append(other)
                with pytest.raises(KnowledgeError) as denied:
                    await knowledge.search(other, "服务", 5, (kb,), owner_id=TEST_OWNER)
                assert denied.value.code == "knowledge_base_not_found"
                with pytest.raises(KnowledgeError):
                    await knowledge.read_document(
                        other, doc.id, UUID(citation["chunk_id"]), (kb,), owner_id=TEST_OWNER
                    )
                with pytest.raises(KnowledgeError):
                    await knowledge.read_document(
                        kb, uuid4(), UUID(citation["chunk_id"]), owner_id=TEST_OWNER
                    )
                async with pool.connection() as conn:
                    await conn.execute(
                        "UPDATE documents SET index_version = 2 WHERE id = %s", (doc.id,)
                    )
                with pytest.raises(KnowledgeError):
                    await knowledge.read_document(
                        kb, doc.id, UUID(citation["chunk_id"]), owner_id=TEST_OWNER
                    )
                async with pool.connection() as conn:
                    await conn.execute(
                        "UPDATE documents SET index_version = 1 WHERE id = %s", (doc.id,)
                    )
                await knowledge.delete(kb, doc.id, owner_id=TEST_OWNER)
                with pytest.raises(KnowledgeError, match="不可用"):
                    await knowledge.read_document(
                        kb, doc.id, UUID(citation["chunk_id"]), owner_id=TEST_OWNER
                    )
                assert await knowledge.search(kb, "服务", 5, owner_id=TEST_OWNER) == []
            finally:
                await cleanup(pool, saver, [id])

"""官方异步流到公开数据的适配；不暴露工具参数和内部内容块。"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import suppress
from uuid import uuid4

import anyio
from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage
from langgraph.graph.state import CompiledStateGraph

from app.models.session import AgentEvent, KnowledgeContext


class AgentResultError(Exception):
    """模型未产生可用的最终回答。"""


class AgentRuntime:
    def __init__(self, graph: CompiledStateGraph, tool_names: set[str]) -> None:
        self.graph = graph
        self.tool_names = tool_names

    async def stream(
        self, thread_id: str, message: str, context: KnowledgeContext | None = None
    ) -> AsyncIterator[AgentEvent]:
        public_ids = {}
        final = None
        stream = self.graph.astream(
            {"messages": [{"role": "user", "content": message}]},
            config={"configurable": {"thread_id": thread_id}, "recursion_limit": 100},
            stream_mode=["messages", "custom", "values"],
            durability="sync",
            context=context or KnowledgeContext(),
        )
        pending = None
        try:
            while True:
                # 官方图用 asyncio 管理子任务。隔离单次 anext，断连时只取消一次，
                # 避免 AnyIO 的重复取消中断图自身的 checkpoint/子任务清理。
                pending = asyncio.create_task(anext(stream))
                try:
                    mode, data = await asyncio.shield(pending)
                except StopAsyncIteration:
                    break
                if mode == "messages":
                    chunk, metadata = data
                    if (
                        isinstance(chunk, AIMessageChunk)
                        and metadata.get("langgraph_node") == "model"
                    ):
                        text = "".join(
                            b["text"] for b in chunk.content_blocks if b["type"] == "text"
                        )
                        if text:
                            id = public_ids.setdefault(chunk.id, str(uuid4()))
                            yield AgentEvent("delta", {"message_id": id, "text": text})
                elif mode == "custom":
                    if data.get("name") in self.tool_names:
                        yield AgentEvent(
                            "tool", {key: data[key] for key in ("tool_call_id", "name", "status")}
                        )
                elif mode == "values":
                    messages = data.get("messages", [])
                    if messages:
                        final = messages[-1]
                        if any(
                            isinstance(m, ToolMessage) and m.status == "error" for m in messages
                        ):
                            raise AgentResultError("工具执行失败")
        finally:
            with anyio.move_on_after(5, shield=True):
                if pending is not None and not pending.done():
                    pending.cancel()
                    with suppress(asyncio.CancelledError):
                        await pending
                await stream.aclose()
        # 退出 astream 后，官方 pending checkpoint 写入已完成。
        if not isinstance(final, AIMessage) or final.tool_calls:
            raise AgentResultError("模型未产生最终回答")
        answer = "".join(b["text"] for b in final.content_blocks if b["type"] == "text")
        if not answer.strip():
            raise AgentResultError("模型返回空回答")
        yield AgentEvent("result", {"answer": answer})

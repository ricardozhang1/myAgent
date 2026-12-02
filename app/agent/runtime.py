"""官方异步流到公开数据的适配；不暴露工具参数和内部内容块。"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import suppress
from uuid import uuid4

import anyio
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    ToolMessage,
    get_notification_metadata,
)
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command

from app.models.session import AgentEvent, KnowledgeContext


class AgentResultError(Exception):
    """模型未产生可用的最终回答。"""


def tool_failed(message: object) -> bool:
    if not isinstance(message, ToolMessage) or message.status != "error":
        return False
    notice = get_notification_metadata(message) or {}
    return not (
        notice.get("source") == "hitl_interrupt_decision"
        and notice.get("data", {}).get("decision") == "reject"
    )


class AgentRuntime:
    def __init__(self, graph: CompiledStateGraph, tool_names: set[str]) -> None:
        self.graph = graph
        self.tool_names = tool_names

    async def stream(
        self,
        thread_id: str,
        message: str | None,
        context: KnowledgeContext | None = None,
        *,
        resume: dict | None = None,
    ) -> AsyncIterator[AgentEvent]:
        public_ids = {}
        final = None
        interrupts = ()
        stream = self.graph.astream(
            Command(resume=resume)
            if resume is not None
            else {"messages": [{"role": "user", "content": message}]},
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
                        and metadata.get("lc_agent_name") != "knowledge_researcher"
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
                    interrupts = data.get("__interrupt__", ())
                    messages = data.get("messages", [])
                    if messages:
                        final = messages[-1]
                        if any(tool_failed(m) for m in messages):
                            raise AgentResultError("工具执行失败")
        finally:
            with anyio.move_on_after(5, shield=True):
                if pending is not None and not pending.done():
                    pending.cancel()
                    with suppress(asyncio.CancelledError):
                        await pending
                await stream.aclose()
        # 退出 astream 后，官方 pending checkpoint 写入已完成。
        if interrupts:
            if len(interrupts) != 1:
                raise AgentResultError("只允许一个知识入库审批中断")
            interrupt = interrupts[0]
            yield AgentEvent(
                "interrupt", {"interrupt_id": interrupt.id, "request": interrupt.value}
            )
            return
        if not isinstance(final, AIMessage) or final.tool_calls:
            raise AgentResultError("模型未产生最终回答")
        answer = "".join(b["text"] for b in final.content_blocks if b["type"] == "text")
        if not answer.strip():
            raise AgentResultError("模型返回空回答")
        yield AgentEvent("result", {"answer": answer})

    async def pending(self, thread_id: str) -> list[dict]:
        snapshot = await self.graph.aget_state({"configurable": {"thread_id": thread_id}})
        return [{"interrupt_id": item.id, "request": item.value} for item in snapshot.interrupts]

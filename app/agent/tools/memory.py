"""注入长期记忆用例；所有者与审批由可信运行时提供。"""

import json
from collections.abc import Awaitable, Callable
from typing import Annotated
from uuid import UUID

from langchain.tools import ToolRuntime, tool
from pydantic import Field

from app.agent.runtime import AgentResultError
from app.models.memory import Memory, MemoryProposal
from app.models.session import KnowledgeContext


def create_memory_tools(
    save: Callable[..., Awaitable[Memory]], search: Callable[..., Awaitable[list[Memory]]]
) -> list:
    @tool
    async def remember(proposal: MemoryProposal, runtime: ToolRuntime[KnowledgeContext]) -> str:
        """仅在用户明确要求记住偏好或事实时提案，经用户原样批准才保存长期记忆。"""
        approved = runtime.context.approved_memory
        if (
            runtime.context.owner_id is None
            or approved is None
            or approved["tool_call_id"] != runtime.tool_call_id
            or approved["proposal"] != proposal.model_dump(mode="json")
        ):
            raise AgentResultError("记忆写入缺少匹配的可信审批")
        memory = await save(
            proposal, owner_id=runtime.context.owner_id, memory_id=UUID(approved["memory_id"])
        )
        return json.dumps({"memory_id": str(memory.id), "status": "saved"})

    @tool
    async def recall_memories(
        runtime: ToolRuntime[KnowledgeContext],
        query: Annotated[str, Field(max_length=200)] = "",
    ) -> str:
        """读取本人的长期记忆，query 为不区分大小写的字面子串，空串返回最近十项。"""
        if runtime.context.owner_id is None:
            raise AgentResultError("记忆读取缺少可信身份")
        rows = await search(query, owner_id=runtime.context.owner_id)
        return json.dumps(
            {"memories": [{"id": str(row.id), "content": row.content} for row in rows]},
            ensure_ascii=False,
        )

    return [remember, recall_memories]

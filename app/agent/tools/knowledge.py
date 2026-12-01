"""注入知识用例；工具权限固定于服务端运行时上下文。"""

import json
from collections.abc import Awaitable, Callable
from typing import Annotated
from uuid import UUID

from langchain.tools import ToolRuntime, tool
from pydantic import Field

from app.agent.runtime import AgentResultError
from app.models.knowledge import SearchResult
from app.models.session import KnowledgeContext


def evidence_rows(context: KnowledgeContext, results: list[SearchResult]) -> list[dict]:
    rows = []
    for result in results:
        # 证据编号仅在本轮生效，同一 chunk 重复读取复用编号。
        id = next(
            (
                key
                for key, value in context.evidence.items()
                if value["chunk_id"] == str(result.chunk_id)
            ),
            str(len(context.evidence) + 1),
        )
        citation = {
            "id": id,
            "knowledge_base_id": str(result.knowledge_base_id),
            "document_id": str(result.document_id),
            "chunk_id": str(result.chunk_id),
            "title": result.title,
            "source": result.source,
        }
        context.evidence[id] = citation
        rows.append({**citation, "content": result.content})
    return rows


def create_knowledge_tools(
    search: Callable[..., Awaitable[list[SearchResult]]],
    read: Callable[..., Awaitable[list[SearchResult]]],
) -> list:
    def output(context: KnowledgeContext, results: list[SearchResult]) -> str:
        content = json.dumps({"results": evidence_rows(context, results)}, ensure_ascii=False)
        if len(content) > 20000:
            raise AgentResultError("知识工具输出超过 20000 字符，请缩小 top_k")
        return content

    @tool
    async def search_knowledge(
        knowledge_base_id: UUID,
        query: Annotated[str, Field(min_length=1, max_length=20000, pattern=r"\S")],
        runtime: ToolRuntime[KnowledgeContext],
        top_k: Annotated[int, Field(ge=1, le=20)] = 5,
    ) -> str:
        """搜索会话允许的知识库；返回证据编号、来源与原文。无结果表示证据不足。"""
        if runtime.context.owner_id is None:
            raise AgentResultError("缺少可信调用者身份")
        results = await search(
            knowledge_base_id,
            query,
            top_k,
            runtime.context.knowledge_base_ids,
            owner_id=runtime.context.owner_id,
        )
        return output(runtime.context, results)

    @tool
    async def read_document(
        knowledge_base_id: UUID,
        document_id: UUID,
        chunk_id: UUID,
        runtime: ToolRuntime[KnowledgeContext],
    ) -> str:
        """以检索返回的 chunk_id 为锚点，补读该文档前后各一个片段。"""
        if runtime.context.owner_id is None:
            raise AgentResultError("缺少可信调用者身份")
        results = await read(
            knowledge_base_id,
            document_id,
            chunk_id,
            runtime.context.knowledge_base_ids,
            owner_id=runtime.context.owner_id,
        )
        return output(runtime.context, results)

    return [search_knowledge, read_document]

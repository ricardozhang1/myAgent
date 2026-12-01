"""审批后执行的知识入库工具；权限来自可信运行时。"""

import json
from collections.abc import Awaitable, Callable
from uuid import UUID

from langchain.tools import ToolRuntime, tool
from langchain_core.tools import BaseTool

from app.agent.runtime import AgentResultError
from app.models.approval import KnowledgeImport
from app.models.knowledge import Document
from app.models.session import KnowledgeContext


def create_knowledge_write_tool(import_document: Callable[..., Awaitable[Document]]) -> BaseTool:
    @tool
    async def import_knowledge(
        proposal: KnowledgeImport, runtime: ToolRuntime[KnowledgeContext]
    ) -> str:
        """提出文本知识入库申请。仅能写入会话范围内自己的库，须由用户原样批准后执行。"""
        approved = runtime.context.approved_import
        if (
            runtime.context.owner_id is None
            or approved is None
            or approved["tool_call_id"] != runtime.tool_call_id
            or approved["proposal"] != proposal.model_dump(mode="json")
        ):
            raise AgentResultError("知识写入缺少匹配的可信审批")
        doc = await import_document(
            proposal.knowledge_base_id,
            proposal.title,
            proposal.content,
            proposal.source,
            owner_id=runtime.context.owner_id,
            scope=runtime.context.knowledge_base_ids,
            document_id=UUID(approved["document_id"]),
        )
        return json.dumps({"document_id": str(doc.id), "status": doc.status}, ensure_ascii=False)

    return import_knowledge

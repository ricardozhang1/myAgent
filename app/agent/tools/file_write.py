"""通过注入回调执行已批准的文件写入。"""

import json
from collections.abc import Awaitable, Callable

from langchain.tools import ToolRuntime, tool
from langchain_core.tools import BaseTool

from app.agent.runtime import AgentResultError
from app.models.approval import FileWrite
from app.models.session import KnowledgeContext


def create_file_write_tool(write: Callable[..., Awaitable[dict]]) -> BaseTool:
    @tool
    async def write_sandbox_file(
        proposal: FileWrite, runtime: ToolRuntime[KnowledgeContext]
    ) -> str:
        """申请创建、覆盖或追加隔离输出文件。path 仅文件名，最多 20000 字符。

        expected_sha256 为原文件摘要；null 表示仅创建新文件。必须等待所有者批准。
        """
        approved = runtime.context.approved_file_write
        if (
            runtime.context.owner_id is None
            or approved is None
            or approved["tool_call_id"] != runtime.tool_call_id
            or approved["proposal"] != proposal.model_dump(mode="json")
        ):
            raise AgentResultError("文件写入缺少匹配的可信审批")
        return json.dumps(
            await write(proposal, owner_id=runtime.context.owner_id), ensure_ascii=False
        )

    return write_sandbox_file


def create_output_read_tool(read: Callable[..., Awaitable[dict]]) -> BaseTool:
    @tool
    async def read_sandbox_file(path: str, runtime: ToolRuntime[KnowledgeContext]) -> str:
        """读取自己的隔离输出文件与 SHA-256，供覆盖/追加提案使用；path 仅文件名。"""
        if runtime.context.owner_id is None:
            raise AgentResultError("缺少文件所有者")
        return json.dumps(await read(path, owner_id=runtime.context.owner_id), ensure_ascii=False)

    return read_sandbox_file


def create_sandbox_read_tool(read: Callable[..., Awaitable[dict]]) -> BaseTool:
    @tool
    async def read_sandbox_file(path: str, runtime: ToolRuntime[KnowledgeContext]) -> str:
        """读取本人隔离输出目录的文件，返回正文和 SHA-256；覆盖或追加前先读取摘要。"""
        if runtime.context.owner_id is None:
            raise AgentResultError("缺少可信文件所有者")
        return json.dumps(await read(path, owner_id=runtime.context.owner_id), ensure_ascii=False)

    return read_sandbox_file

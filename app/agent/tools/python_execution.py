"""隔离 Python 工具；只调用经装配注入的业务能力。"""

import json
from collections.abc import Awaitable, Callable

from langchain.tools import ToolRuntime, tool
from langchain_core.tools import BaseTool

from app.agent.runtime import AgentResultError
from app.models.approval import PythonExecution
from app.models.session import KnowledgeContext


def create_python_tool(execute: Callable[..., Awaitable[dict]]) -> BaseTool:
    @tool
    async def run_python(proposal: PythonExecution, runtime: ToolRuntime[KnowledgeContext]) -> str:
        """申请在禁网的一次性容器运行 Python。输入为本人输出文件名到 SHA-256 的映射。

        仅返回 stdout/stderr，不保存容器文件；处理结果请 print，持久化另行申请文件写入。
        必须经所有者原样批准，每轮与其他写工具合计最多一次。
        """
        approved = runtime.context.approved_python
        if (
            runtime.context.owner_id is None
            or approved is None
            or approved["tool_call_id"] != runtime.tool_call_id
            or approved["proposal"] != proposal.model_dump(mode="json")
        ):
            raise AgentResultError("Python 执行缺少匹配的可信审批")
        return json.dumps(
            await execute(proposal, owner_id=runtime.context.owner_id), ensure_ascii=False
        )

    return run_python

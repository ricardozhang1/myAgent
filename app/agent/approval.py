"""官方 HITL 与单轮写入提案边界。"""

from langchain.agents.middleware import HumanInTheLoopMiddleware, after_model

from app.agent.runtime import AgentResultError


@after_model
async def one_import_proposal(state, runtime):
    calls = state["messages"][-1].tool_calls
    if any(call["name"] == "import_knowledge" for call in calls):
        if runtime.context.write_requested or len(calls) != 1:
            raise AgentResultError("每轮只允许一次独立的知识入库提案")
        runtime.context.write_requested = True


def approval_middleware() -> list:
    return [
        one_import_proposal,
        HumanInTheLoopMiddleware(
            interrupt_on={"import_knowledge": {"allowed_decisions": ["approve", "reject"]}},
            interrupt_mode="per_call",
            description_prefix="知识入库需要会话所有者审批",
        ),
    ]

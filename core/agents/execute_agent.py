from langgraph.prebuilt import create_react_agent

from backend.utils.loop_guard import guarded_tool_node
from core.agents.context import AgentGraphState
from core.prompts.prompts import EXECUTE_AGENT_SYSTEM_PROMPT
from core.tools.plan_tools import plan_status, plan_update, plan_update_handoff
from core.tools.python_executor import python_executor, reset_python_state
from core.tools.read_files import read_files


def build_execute_agent(
    llm,
    pre_model_hook=None,
    *,
    name: str = "execute_agent",
    prompt: str | None = None,
    hand_back: bool = False,
):
    """
    Create an execute agent.

    Args:
        llm: Language model instance.
        pre_model_hook: Optional pre-model hook.
        name: Node/agent name used by LangGraph.
        prompt: System prompt. Defaults to the plan-following prompt.
        hand_back: End the agent's turn as soon as a step is recorded, by
            giving it the `return_direct` binding of `plan_update`. This is the
            step-wise handoff, and it is the whole of it: the gate that reads
            `plan.md` already decides what to review and where the loop goes
            next, but it only runs once this agent returns. Off by default —
            the planless routes have one step and nothing to hand back to.
    """

    tools = [
        python_executor,
        reset_python_state,
        read_files,
        plan_status,
        plan_update_handoff if hand_back else plan_update,
    ]
    return create_react_agent(
        model=llm,
        tools=guarded_tool_node(tools),
        name=name,
        prompt=prompt if prompt is not None else EXECUTE_AGENT_SYSTEM_PROMPT,
        pre_model_hook=pre_model_hook,
        state_schema=AgentGraphState,
    )

from typing import Any, Sequence

from langchain_core.messages import BaseMessage, HumanMessage
from langgraph.prebuilt import create_react_agent

from app.config import PLANNING_PROBE_MAX_CALLS
from backend.utils.loop_guard import guarded_tool_node
from core.agents.context import AgentGraphState
from core.prompts.prompts import PLANNING_AGENT_SYSTEM_PROMPT
from core.tools.python_executor import python_executor
from core.tools.read_files import read_files

# Orientation, not execution. The planner may look at what it is planning over — does
# the uploaded file parse, what are its columns, does the identifier resolve — because
# a plan built on a guess about its inputs is a plan the human approves on a guess too.
# It may not start the work: that is what approval is for.
PLANNING_TOOLS = [read_files, python_executor]


def _probe_calls_used(messages: Sequence[BaseMessage]) -> int:
    """Tool calls this planning pass has already spent.

    Counted back to the last human message, so the budget refreshes when the
    human asks for a revision: a revision request is a new question about the
    plan, and may legitimately need one more look.
    """
    used = 0
    for message in reversed(messages or ()):
        if isinstance(message, HumanMessage):
            break
        if getattr(message, "name", None) != "planning_agent":
            continue
        used += len(getattr(message, "tool_calls", None) or [])
    return used


def build_planning_agent(
    llm,
    pre_model_hook=None,
):
    """
    Create core planning agent.

    The planning agent reasons from the conversation and produces the plan for
    human review. It carries `read_files` and `python_executor` for exploratory
    checks only, under a hard budget: once `PLANNING_PROBE_MAX_CALLS` calls are
    spent the model is resolved without tools, so the next turn can only be the
    plan. The prompt says the same thing, but a prompt is not a stop, and an
    executor-grade interpreter in front of an un-approved plan is exactly where
    a planner starts doing the task.

    Args:
        llm: Language model instance
        pre_model_hook: Optional pre-model hook.

    Returns:
        Planning agent
    """

    if PLANNING_PROBE_MAX_CALLS <= 0:
        return create_react_agent(
            model=llm,
            tools=guarded_tool_node([]),
            name="planning_agent",
            prompt=PLANNING_AGENT_SYSTEM_PROMPT,
            pre_model_hook=pre_model_hook,
            state_schema=AgentGraphState,
        )

    model_with_tools = llm.bind_tools(PLANNING_TOOLS)

    def select_model(state: Any, runtime: Any = None):
        """The model for this turn: with tools while the budget holds, without it after.

        `create_react_agent` binds tools itself only for a static model; with a
        callable here the binding is ours, which is what makes withdrawing them
        possible at all.
        """
        messages = state.get("messages") if isinstance(state, dict) else getattr(state, "messages", None)
        if _probe_calls_used(messages or []) >= PLANNING_PROBE_MAX_CALLS:
            return llm
        return model_with_tools

    return create_react_agent(
        model=select_model,
        tools=guarded_tool_node(PLANNING_TOOLS),
        name="planning_agent",
        prompt=PLANNING_AGENT_SYSTEM_PROMPT,
        pre_model_hook=pre_model_hook,
        state_schema=AgentGraphState,
    )

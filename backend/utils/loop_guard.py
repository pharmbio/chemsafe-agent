'''Stop an agent that has stopped choosing, by refusing the Nth identical tool call.

A deterministic tool returns what it returned last time. If the model re-sends the same
call anyway, the next turn's prompt carries no information the previous one did not, so
the next sample is drawn from the same distribution and the call comes back again: an
absorbing state that ends only when `RECURSION_LIMIT` kills the run, with nothing
recorded and the user's conversation lost. It is not a decoding accident that sampling
fixes - the sibling project measured four completions of one looping prompt and got one
distinct output at temperature 0 and three at 0.7, then watched a real run loop 22 times
anyway, having already seen 107 byte-identical `python_executor` calls in another.

The prompts already say to recover by changing the approach rather than repeating it,
and the agent repeats anyway: obeying that rule needs the model to notice the repeat,
which is exactly what it is failing to do. So this is enforced where it can be checked
rather than taught where it can be read past, and the refusal arrives the same way a
tool result does - as the newest thing in the agent's context.

Where it hooks in: `ToolNode` takes `wrap_tool_call` / `awrap_tool_call`, and
`create_react_agent` accepts a prepared `ToolNode` in place of a tool list. So
`guarded_tool_node` is a drop-in for the `tools=[...]` argument of every agent builder
in `core/agents/`, and no agent can be given tools without it. The request the wrapper
receives carries the graph state, which is where the unmodified message history is: the
`pre_model_hook` rewrites `llm_input_messages`, not `messages`, so compression cannot
hide a repeat from the guard.

The first `TOOL_REPEAT_LIMIT - 1` identical calls run normally - a retry after a
transient failure is legitimate work - and only an unbroken run counts, so an agent
alternating between two calls is left alone. It is making a choice, however poor.
'''

from __future__ import annotations

from typing import Any, Dict, List, Sequence

from langchain_core.messages import ToolMessage
from langgraph.prebuilt import ToolNode

from app.config import TOOL_REPEAT_LIMIT, logger


def call_signature(tool_call: Dict[str, Any]) -> str:
    '''A stable key for "the same call again": the tool name and its arguments.

    Arguments are compared by their repr with keys sorted, so two calls that differ only
    in the order the model happened to emit the keys count as one call - which is what
    the agent experiences, since the tool does the same thing either way.

    Parameters:
    ---------
    tool_call (dict): the `tool_call` entry from an `AIMessage`.

    Returns:
    ----------
    signature (str): the key to compare against earlier calls.
    '''

    args = tool_call.get("args")
    if isinstance(args, dict):
        rendered = repr(sorted((str(key), repr(value)) for key, value in args.items()))
    else:
        rendered = repr(args)
    return f"{tool_call.get('name')}::{rendered}"


def consecutive_repeats(messages: Sequence[Any], signature: str) -> int:
    '''How many times this exact call ends the agent's turns unbroken, newest first.

    Walks back over the agent's own turns and stops at the first call that is something
    else. **The call being judged is counted**: `ToolNode` reads the calls it is about to
    run out of the last message in this same list, so by the time the guard sees the
    state the current `AIMessage` is already in it. A first attempt therefore answers 1,
    not 0, and `TOOL_REPEAT_LIMIT` reads as "the Nth identical call is refused".

    Parameters:
    ---------
    messages (sequence): the agent's message list, oldest first.
    signature (str): the signature of the call about to run.

    Returns:
    ----------
    attempt (int): which identical attempt in a row this one is.
    '''

    repeats = 0
    for message in reversed(list(messages or ())):
        calls = getattr(message, "tool_calls", None)
        if not calls:
            continue
        for call in reversed(calls):
            if call_signature(call) != signature:
                return repeats
            repeats += 1
    return repeats


def _messages_of(state: Any) -> List[Any]:
    '''The message list out of whichever shape of state the node was handed.'''

    if isinstance(state, dict):
        return state.get("messages") or []
    return getattr(state, "messages", None) or []


def _refusal(request: Any) -> ToolMessage | None:
    '''The tool result for a call the guard will not run, or `None` to let it through.

    Phrased as what was not done, why, and that the way out is a different approach.
    Deliberately short and without suggestions: which approach to try instead is the
    agent's to choose, it has its own tools and its plan to choose from, and a list of
    hints here would have to name tools that not every agent holds.

    Parameters:
    ---------
    request (ToolCallRequest): the call about to run, carrying the graph state.

    Returns:
    ----------
    message (ToolMessage | None): an error result answering the call, or None.
    '''

    if TOOL_REPEAT_LIMIT <= 0:
        return None
    tool_call = request.tool_call
    attempt = consecutive_repeats(_messages_of(request.state), call_signature(tool_call))
    if attempt < TOOL_REPEAT_LIMIT:
        return None

    name = tool_call.get("name")
    logger.warning("Refused repeat #%d of %s", attempt, name)
    earlier = attempt - 1
    previous = "The previous one" if earlier == 1 else f"The previous {earlier}"
    return ToolMessage(
        content=(
            f"Refused: this is call {attempt} of `{name}` with identical arguments, "
            f"and it was not run. {previous} returned the same thing, so this one would "
            "too. Try another approach."
        ),
        # Answering the call it refused is not a nicety: an unanswered tool call is
        # rejected by the chat API on the next turn, which would trade a loop for a crash.
        tool_call_id=tool_call["id"],
        name=name,
        status="error",
    )


def _wrap(request: Any, handler):
    return _refusal(request) or handler(request)


async def _awrap(request: Any, handler):
    refusal = _refusal(request)
    if refusal is not None:
        return refusal
    return await handler(request)


def guarded_tool_node(tools: Sequence[Any], **kwargs: Any) -> ToolNode:
    '''The tool node every agent is built with: these tools, behind the repeat guard.

    Both hooks are installed because the app streams its runs, so the async one is what
    production uses, while the sync one is what a plain `.invoke()` and the tests reach.

    Parameters:
    ---------
    tools (sequence): the tools this agent holds.
    kwargs: passed through to `ToolNode` (its `name`, for instance).

    Returns:
    ----------
    node (ToolNode): pass it to `create_react_agent` in place of the tool list.
    '''

    return ToolNode(list(tools), wrap_tool_call=_wrap, awrap_tool_call=_awrap, **kwargs)


__all__ = ["call_signature", "consecutive_repeats", "guarded_tool_node"]

'''Chat models, all of them from the Open LLM service.

Every chat model in the system is built here, so the API it talks to and the shape of
what it returns are decided in one place. Model *ids* still live only in
`app/config.py`; this module decides how a model is called, not which one.

The service is SciLifeLab's: an OpenAI-*compatible* Chat Completions endpoint in front
of open-weight models. `langchain-openai` is the client because that is the protocol,
not because there is an OpenAI account behind it - there is not.

Three reasons this is a module rather than `init_chat_model(..., model_provider="openai")`
left in place with a base URL added:

* **The served ids contain a slash.** `Qwen/Qwen3.8-27B` reads as `provider/model` to
  `init_chat_model`, which is the one thing it is allowed to split on.
* **Temperature and `extra_body` have to reach every call.** The graph builds models in
  five places; a setting that has to be repeated in five places is a setting that will
  be missed in one.
* **There is no `/responses` route** - a request there is answered `405 Method Not
  Allowed` - so nothing here may quietly opt into it. CHESS was already on Chat
  Completions, so `AIMessage.content` is a plain string before and after this move, and
  checkpointed conversations load unchanged.

`disable_streaming` is the one per-caller choice. A helper whose output is a Pydantic
object has nothing to show token by token, and the run's event stream keys the timeline
on streamed chunks, so the judges and classifiers are built without it.
'''

from __future__ import annotations

from langchain_openai import ChatOpenAI

from app.config import (
    OPENLLM_API_KEY,
    OPENLLM_BASE_URL,
    OPENLLM_EXTRA_BODY,
    OPENLLM_TEMPERATURE,
    logger,
)


def build_chat_model(model_name: str, *, stream: bool = True) -> ChatOpenAI:
    '''A chat model on the Open LLM service.

    Parameters:
    ---------
    model_name (str): the served model id, from `app/config.py`.
    stream (boolean): whether the model may stream when a caller asks it to.

    Returns:
    ----------
    model (ChatOpenAI): the configured chat model.
    '''

    if not OPENLLM_API_KEY:
        raise RuntimeError("OPENLLM_API_KEY is not set; put it in .env before starting the app.")
    extra = {"extra_body": dict(OPENLLM_EXTRA_BODY)} if OPENLLM_EXTRA_BODY else {}
    return ChatOpenAI(
        model=model_name,
        api_key=OPENLLM_API_KEY,
        base_url=OPENLLM_BASE_URL,
        temperature=OPENLLM_TEMPERATURE,
        disable_streaming=not stream,
        **extra,
    )


async def check_llm_connectivity(model_name: str) -> bool:
    '''One small call to the service at startup, logged either way.

    A wrong base URL, a missing key or a model id the service does not serve then shows
    up as one line in the log, rather than as a failure several layers inside the first
    user's run. Deliberately not fatal: the service being briefly unreachable should not
    stop the app from serving its pages.

    Parameters:
    ---------
    model_name (str): the model id to probe with.

    Returns:
    ----------
    reachable (boolean): whether the call came back.
    '''

    try:
        await build_chat_model(model_name, stream=False).ainvoke("ping")
    except Exception as error:
        logger.warning(
            "Open LLM service is not reachable with %s (%s: %s).",
            model_name,
            type(error).__name__,
            error,
        )
        return False
    logger.info("Open LLM service ready (%s).", model_name)
    return True

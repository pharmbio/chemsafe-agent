from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
from pathlib import Path

from dotenv import load_dotenv


REPO_ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = REPO_ROOT / ".env"

load_dotenv(ENV_PATH)
load_dotenv()


def _int_env(name: str, default: int) -> int:
    """An integer from the environment, falling back to `default` when unusable."""

    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _json_env(name: str, default: dict) -> dict:
    """A JSON object from the environment, falling back to `default` when unusable."""

    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        parsed = json.loads(raw)
    except ValueError:
        logging.getLogger("chemsafe").warning("%s is not valid JSON; using the default.", name)
        return default
    if not isinstance(parsed, dict):
        logging.getLogger("chemsafe").warning("%s must be a JSON object; using the default.", name)
        return default
    return parsed


logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s - %(message)s",
)
logger = logging.getLogger("chemsafe")

# --- LLM service --------------------------------------------------------------
# Every model CHESS uses - chat, vision and embedding - is served by SciLifeLab's
# Open LLM service: an OpenAI-*compatible* Chat Completions endpoint in front of
# open-weight models. There is no OpenAI account behind this app any more, and no
# `OPENAI_API_KEY`.
#
# "OpenAI-compatible" is the wire protocol, not the vendor: `langchain-openai` is
# still the client and `openai` is still a dependency, because that is the SDK the
# endpoint speaks. What that protocol does not carry here is the `/responses` route
# (a request there is answered `405 Method Not Allowed`), so the app is on Chat
# Completions and `AIMessage.content` is a plain string. Nothing had to change for
# that - CHESS was never on the Responses API - and `_coerce_text` in
# `core/agents/context.py` still reads list content, so checkpointed threads load.
#
# The key is the one thing that cannot be written down here, so it is the only thing
# `.env` carries. The base URL, the model ids and the temperature are constants rather
# than `os.environ.get` with a default, because a default that `.env` also sets is two
# sources of truth and the file silently wins. The per-role variables below are the
# supported override, and `OPENLLM_EXTRA_BODY` stays environment-readable because it
# is the escape hatch for a model that rejects the default.
OPENLLM_API_KEY = os.environ.get("OPENLLM_API_KEY")

OPENLLM_BASE_URL = "https://openllm.scilifelab.se/api"
# Ids served at the time of writing, each checked against the endpoint:
#   Qwen/Qwen3.8-27B   262k context, tool calls, structured output, multimodal.
#   Qwen3-235B-A22B    tool calls and structured output, slower, *not* multimodal
#                      despite what the service's own metadata claims.
#   Mistral-Large-3-675B-Instruct-2512-NVFP4
#                      tool calls, but only with OPENLLM_EXTRA_BODY={} (see below).
#   gemma3-27b         multimodal, but emits no tool calls at all: it answers chat
#                      and so looks healthy, while no agent here can use it.
#   bge-m3             embeddings, 1024 dimensions. Not a chat model.
OPENLLM_MODEL = "Qwen/Qwen3.8-27B"
# The OpenAI reasoning models rejected a temperature; these take one, and **not 0**.
# At 0 a repeated tool call is an absorbing state: `python_executor` is deterministic,
# so it returns what it returned last time, the additions to the prompt carry no new
# information, the argmax does not move, and the agent re-sends the identical call
# until `RECURSION_LIMIT` ends the run. Raising the temperature narrows that window but
# does not close it, which is why `TOOL_REPEAT_LIMIT` below is the actual bound.
OPENLLM_TEMPERATURE = 1.0
# Passed straight through to the serving stack on every call. The default turns Qwen3's
# thinking mode off: left on, the `<think>` block arrives as ordinary content and lands
# in the transcript, in the plan the human approves and in the report. It is a vLLM
# chat-template argument and not universal - Mistral-Large refuses it outright
# (*"chat_template is not supported for Mistral tokenizers"*), so that model needs
# `OPENLLM_EXTRA_BODY={}`.
OPENLLM_EXTRA_BODY = _json_env(
    "OPENLLM_EXTRA_BODY", {"chat_template_kwargs": {"enable_thinking": False}}
)

if not OPENLLM_API_KEY:
    logger.warning("OPENLLM_API_KEY is not set; model calls will fail.")

APP_TITLE = os.environ.get("APP_TITLE", "CHESS")
APP_VERSION = os.environ.get("APP_VERSION", "2.1")
APP_DESCRIPTION = os.environ.get(
    "APP_DESCRIPTION",
    "Planning-first chemical safety workflow assistant with human approval and scoped outputs.",
)
DATABASE_URL = os.environ.get("DATABASE_URL")

PERSISTENCE_ROOT = Path(
    os.environ.get("PERSISTENCE_ROOT", REPO_ROOT / "persistence")
).resolve()
DATA_ROOT = Path(os.environ.get("DATA_ROOT", PERSISTENCE_ROOT / "uploaded_data")).resolve()
RESULTS_ROOT = Path(os.environ.get("RESULTS_ROOT", PERSISTENCE_ROOT / "results")).resolve()
MEMORY_ROOT = Path(os.environ.get("MEMORY_ROOT", PERSISTENCE_ROOT / "memory")).resolve()

for directory in (
    PERSISTENCE_ROOT,
    DATA_ROOT,
    RESULTS_ROOT,
    MEMORY_ROOT,
):
    directory.mkdir(parents=True, exist_ok=True)

POSTGRES_POOL_MIN_SIZE = 2
POSTGRES_POOL_MAX_SIZE = 10
POSTGRES_POOL_TIMEOUT = 30

DEFAULT_USER_ID = os.environ.get("CHEMSAFE_DEFAULT_USER_ID", "local-user")
DEFAULT_CONVERSATION_TITLE = os.environ.get(
    "CHEMSAFE_DEFAULT_CONVERSATION_TITLE",
    "New conversation",
)
AUTH_PEPPER = os.environ.get("AUTH_PEPPER", "")
AUTH_REFRESH_EXPIRES_DAYS = 7


def _download_token_secret() -> bytes:
    """Key that signs download links."""
    configured = os.environ.get("DOWNLOAD_TOKEN_SECRET")
    if configured:
        return configured.encode("utf-8")
    if AUTH_PEPPER:
        return hashlib.sha256(f"chemsafe-download:{AUTH_PEPPER}".encode("utf-8")).digest()
    logger.warning(
        "Neither DOWNLOAD_TOKEN_SECRET nor AUTH_PEPPER is set; signing download "
        "links with a per-process key. Existing links stop working on restart."
    )
    return secrets.token_bytes(32)


DOWNLOAD_TOKEN_SECRET = _download_token_secret()

# Web server.
SERVER_HOST = os.environ.get("SERVER_HOST", "0.0.0.0")
SERVER_PORT = int(os.environ.get("PORT") or os.environ.get("SERVER_PORT") or 7860)
# Force the Secure flag on the session cookie. It is also set automatically when the
# request arrives over HTTPS (directly or through a proxy's X-Forwarded-Proto).
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "").lower() in {"1", "true", "yes"}
GITHUB_URL = os.environ.get("GITHUB_URL", "https://github.com/pharmbio/chemsafe-agent")
DOCS_URL = "/documentation"
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "50"))
PASSWORD_MIN_LENGTH = 8
# How often a running conversation's file list is re-read, so figures appear while a tool runs.
FILE_LIST_REFRESH_INTERVAL_SECONDS = 1.0

# --- Models -------------------------------------------------------------------
# One knob per role, each falling back to OPENLLM_MODEL. The split that used to be
# here - the planner, executor, critic and summariser on the strong model, the routers
# and judges on a `-mini` one - is gone with the OpenAI tiers: the service prices
# nothing per token, so there is no reason to route a role to a weaker model. Set a
# role's variable to override it, which is how one role goes on another served id.
# Every chat model here is built by `backend/utils/chat_models.py`.


def _role_model(name: str) -> str:
    """The model id for one role: its own environment variable, else OPENLLM_MODEL.

    Parameters:
    ---------
    name (str): the environment variable for this role, e.g. `PLANNING_MODEL`.

    Returns:
    ----------
    model_id (str): the model id this role is built with.
    """

    override = os.environ.get(name)
    return override.strip() if override and override.strip() else OPENLLM_MODEL


PLANNING_MODEL = _role_model("PLANNING_MODEL")
EXECUTE_MODEL = _role_model("EXECUTE_MODEL")
SUMMARY_MODEL = _role_model("SUMMARY_MODEL")
APPROVAL_JUDGE_MODEL = _role_model("APPROVAL_JUDGE_MODEL")
CONTEXT_SUMMARY_MODEL = _role_model("CONTEXT_SUMMARY_MODEL")
TASK_CLASSIFIER_MODEL = _role_model("TASK_CLASSIFIER_MODEL")
# Reads a rendered figure, so it has to be a served model that is genuinely
# multimodal (`skills/data_visualization/scripts/figure_check.py`).
FIGURE_CHECK_MODEL = _role_model("FIGURE_CHECK_MODEL")

# The SOP index under `persistence/memory/sop_documents/` is built with this model and
# its vectors mean nothing to any other one, so changing it is a re-index
# (`python -m backend.utils.sop_rag.sop_reindex`), not a restart. Nothing mixes
# silently if that is forgotten: the Chroma collection name carries the model id, so
# another model reads an empty collection and the retriever stops with that message.
SOP_EMBEDDING_MODEL = "bge-m3"

# Which identical consecutive tool call is refused instead of run
# (`backend/utils/loop_guard.py`): at 3, two run and the third does not. A call and a
# retry are legitimate after a transient failure; by the third the agent has stopped
# choosing and is spending the recursion budget on a tool whose answer cannot change.
# 0 disables the guard.
TOOL_REPEAT_LIMIT = _int_env("TOOL_REPEAT_LIMIT", 3)

# Exploratory checks the planner may run before it drafts, with `read_files` and
# `python_executor`: enough to see what an input really is, never enough to start the
# work. Counted per plan presented (the budget refreshes when the human asks for a
# revision) and enforced by withdrawing the tools, not by asking nicely — a planner
# left holding python_executor will otherwise do the task before anyone approved it.
# 0 restores the prompt-only planner.
PLANNING_PROBE_MAX_CALLS = int(os.environ.get("PLANNING_PROBE_MAX_CALLS", "6"))

# Counts every superstep across the graph and its react sub-agents (~2 per
# model+tool exchange). 100 truncated long plan-driven runs mid-execution.
RECURSION_LIMIT = 250

# Token streaming. Coalesced before the browser: one update per token would re-render
# the whole timeline hundreds of times a second.
STREAM_TOKENS = True
STREAM_FLUSH_SECONDS = float(os.environ.get("STREAM_FLUSH_SECONDS", "0.12"))
STREAM_FLUSH_CHARS = 180
SUMMARY_MAX_MESSAGES = 200
SUMMARY_TRIGGER_MIN_MESSAGES_FIRST = 8
SUMMARY_TRIGGER_MIN_MESSAGES = 20
SUMMARY_TRIGGER_CHAR_LIMIT = 12000
MEMORY_MAX_ITEMS = 20
MEMORY_OUTPUTS_MAX_ITEMS = 20

# Turn-anchored context
CONTEXT_KEEP_TURNS = 3
# Bounds on what the compressor itself is asked to read in one pass.
SUMMARY_SOURCE_MAX_CHARS = 120000
SUMMARY_SOURCE_MESSAGE_MAX_CHARS =  8000
# Per-turn caps for the verbatim anchors.
CONTEXT_ANCHOR_REQUEST_MAX_CHARS = 4000
CONTEXT_ANCHOR_REPORT_MAX_CHARS =  6000
CONTEXT_GOAL_MAX_CHARS = 2000
CONTEXT_ARTIFACT_MAX_ITEMS = 25
# Tool traffic inside the live run
TOOL_RESULT_MAX_CHARS = 50000
TOOL_RESULT_RECENT_FULL = 6
TOOL_RESULT_ELIDED_CHARS = 800
# Hard cap on a single python_executor result before it reaches the transcript.
PYTHON_OUTPUT_MAX_CHARS = 20000
# Above this, read_files returns a preview envelope (metadata + head + tail) rather
# than the whole file. Keep well above the largest SKILL.md; skill files are exempt.
READ_FILES_PREVIEW_THRESHOLD_CHARS =  60000
READ_FILES_PREVIEW_HEAD_LINES = 40
READ_FILES_PREVIEW_TAIL_LINES =  10
# Python interpreter sessions retained in memory, keyed by (user, conversation).
PYTHON_SESSION_CACHE_SIZE = 32
# Wall-clock ceiling for one python_executor call; without it a runaway loop hangs
# the run (LangChain runs sync tools in a thread pool, so cancelling cannot kill the
# thread). Generous: a full ECHA toxicology traversal is legitimately slow (0 = off).
PYTHON_EXEC_TIMEOUT_SECONDS = 600
# What agent-written Python may touch (backend/utils/scope_policy.py). A conversation
# reads and writes its own outputs, reads its own uploads, reads skills and the extra
# roots below, and nothing else. `enforce` blocks; `log` only records what it would
# have blocked (use it to roll out on a host whose libraries have not been checked);
# `off` disables the check entirely.
PYTHON_SCOPE_ENFORCEMENT = os.environ.get("PYTHON_SCOPE_ENFORCEMENT", "enforce").strip().lower()
# Skill playbooks and their helper scripts: read-only for the agent.
SKILLS_ROOT = Path(os.environ.get("SKILLS_ROOT", REPO_ROOT / "skills")).resolve()
# More read-only folders (reference data), os.pathsep-separated. Missing ones are skipped.
PYTHON_EXTRA_READ_ROOTS = [
    Path(item).resolve()
    for item in os.environ.get("PYTHON_EXTRA_READ_ROOTS", "").split(os.pathsep)
    if item.strip()
]
# Outbound connections from agent-written Python: `public-only` refuses loopback,
# private, link-local and cloud-metadata addresses (this app's own port, the database,
# cloud credentials); `open` allows everything; `none` refuses every connection.
PYTHON_NETWORK_POLICY = os.environ.get("PYTHON_NETWORK_POLICY", "public-only").strip().lower()
# Private ranges to allow anyway (e.g. an egress proxy): comma-separated CIDRs.
PYTHON_NETWORK_ALLOWED_CIDRS = [
    item.strip() for item in os.environ.get("PYTHON_NETWORK_ALLOWED_CIDRS", "").split(",") if item.strip()
]
# Save figures a run leaves unsaved into the output scope, so none is silently
# lost on a headless server.
FIGURE_AUTOSAVE = True

# Critic agent
CRITIC_ENABLED =  True
CRITIC_MODEL = _role_model("CRITIC_MODEL")
CRITIC_STEPWISE_ENABLED = True
CRITIC_STEPWISE_ALWAYS = True

# Critic budgets
CRITIC_MAX_ROUNDS = 2
# Max round per step
CRITIC_STEP_MAX_ROUNDS = 2
# Step-wise mode
CRITIC_MAX_REVIEWS = 16
CRITIC_STALL_LIMIT = 2

# Gate thresholds
CRITIC_MIN_STEPS = 4
# Failed python_executor calls in a turn before review is worth it; one recovered
# failure is normal, the execute prompt encourages it.
CRITIC_FAILURE_TRIGGER = 2
# Findings carried back to the executor in pinned context.
CRITIC_FINDINGS_MAX = 8
CRITIC_FINDING_MAX_CHARS = 400

# Step-wise isolation
CRITIC_STEPWISE_ISOLATED = True
CRITIC_EVIDENCE_MAX_CHARS = 60000
CRITIC_EVIDENCE_MESSAGE_MAX_CHARS = 6000

# How much checking one review may do, in two numbers that must stay in step.
#
# Measured against the service: one verification round costs exactly three
# super-steps - `pre_model_hook`, `agent`, `tools` - and the verdict node costs one
# more, so a critic allowed N rounds needs `3N + 3`. The old flat limit of 30
# therefore bought nine rounds, and a review of a 30k-character case file wants far
# more: LangGraph raised `GraphRecursionError` part-way through, which arrived as
# "the reviewer returned no readable verdict" with the step recorded unreviewed.
# Left alone, a review that size settled itself after 25 rounds.
#
# `CRITIC_TOOL_BUDGET` is what the critic is *told* it has, in its prompt. It is the
# number that changes behaviour: nothing else makes a critic stop, so it verifies
# until something cuts it off. `CRITIC_TOOL_CEILING` is what the graph allows, and
# it sits well above the budget on purpose - a critic that overshoots by a few
# checks should still return a verdict rather than be cut off with nothing. Only the
# ceiling reaches LangGraph, and both critics are given it: the step-wise one was
# capped at 30 and swallowed the failure, the full-run one was capped at nothing and
# would have let a looping review run to `RECURSION_LIMIT`.
CRITIC_TOOL_BUDGET = 12
CRITIC_TOOL_CEILING = 26
# Three steps a round, plus the closing model turn (2), the verdict node (1), the
# graph's own start step (1), and two of slack. Counted rather than guessed: a limit
# one step short of the ceiling it advertises fails exactly like no budget at all,
# and `tests/test_critic_budget.py` spends the whole ceiling to prove it does not.
CRITIC_RECURSION_LIMIT = 3 * CRITIC_TOOL_CEILING + 6

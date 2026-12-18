from __future__ import annotations

import builtins
import os
import threading
from pathlib import Path
from typing import Any, Dict

from langchain.tools import tool

from app.config import (
    FIGURE_AUTOSAVE,
    PYTHON_EXEC_TIMEOUT_SECONDS,
    PYTHON_OUTPUT_MAX_CHARS,
    PYTHON_SCOPE_ENFORCEMENT,
    PYTHON_SESSION_CACHE_SIZE,
    logger,
)
from backend.utils import figure_capture, library_caches, scope_native, scope_static, scope_trusted
from backend.utils.local_python_executor import (
    BASE_BUILTIN_MODULES,
    ExecutionTimeout,
    InterpreterError,
    local_python_executor,
    reset_executor_state,
    set_attribute_wrapper,
    set_max_executor_sessions,
)
from backend.utils.output_paths import get_current_conversation_id, get_current_user_id
from backend.utils.scope_enforcer import mode_is_off, run_enforced
from backend.utils.scope_policy import build_policy, make_enforcement
from backend.utils.skill_paths import register_skill_scripts

# What the executor may touch is decided in one place, `backend/utils/scope_policy.py`, and applied
# at three points that share it: `scope_static` reads the code before it runs, `scope_enforcer`
# is an audit hook that judges every file, process and socket operation while it runs (from any
# library, not just the injected `open`), and the tools that take a path (`read_files`) ask the
# same policy. A conversation reads and writes its own output folder, reads its uploads and the
# skills, and nothing else: not the repository, not `.env`, not another conversation.

# Makes every skill's helper modules importable as `scripts.<module>`, so a
# SKILL.md can reference its own scripts by short path.
register_skill_scripts()
set_max_executor_sessions(PYTHON_SESSION_CACHE_SIZE)
# Guards native file readers/writers (RDKit, OpenBabel) and hands out the trusted entry points
# (`sop_search`) in a form the agent cannot use to leave its scope.
set_attribute_wrapper(scope_trusted.wrap_attribute)
if FIGURE_AUTOSAVE:
    figure_capture.install()


def _scope_ids():
    """Read the conversation this call belongs to, refusing to guess.

    A missing id used to fall back to a shared ``anonymous-user`` / ``default-thread`` bucket, so
    a lost context quietly became a folder every such call shared.

    Returns:
        ``(user_id, conversation_id)``, or None when either is missing.
    """
    user_id = get_current_user_id()
    conversation_id = get_current_conversation_id()
    if not user_id or not conversation_id:
        return None
    return user_id, conversation_id


def _session_key(user_id: str, conversation_id: str) -> str:
    """Interpreter namespace identity: one per user and conversation."""
    return f"{user_id}::{conversation_id}"


def _bound_output(result):
    """Keep a single tool result from dominating the transcript.

    Whatever is returned here is replayed to the model on every subsequent call
    in the run, so the middle of an oversized dump is dropped rather than the
    tail, which usually holds the answer.
    """
    if isinstance(result, str):
        text = result
    elif isinstance(result, (dict, list, tuple, set)):
        return result
    else:
        text = str(result) if result is not None else None
    if text is None or len(text) <= PYTHON_OUTPUT_MAX_CHARS:
        return result
    head = int(PYTHON_OUTPUT_MAX_CHARS * 0.6)
    tail = PYTHON_OUTPUT_MAX_CHARS - head
    omitted = len(text) - head - tail
    return (
        f"{text[:head]}\n\n"
        f"... [{omitted:,} characters omitted from the middle of this output. "
        "Re-run with narrower selection, aggregation or slicing if you need the "
        "omitted part, or write the full result to a file under the output "
        "scope and read it back in pieces.] ...\n\n"
        f"{text[-tail:]}"
    )

# Modules the model may import *inside* sandboxed code. This list deliberately
# excludes the application's own packages (`app`, `backend`, `core`) and the
# host-access modules (`os`, `sys`, `subprocess`, `dotenv`): sandboxed code has
# no business importing those, and `app`/`backend`/`core` would expose the
# interpreter internals and the Open LLM/DB credentials loaded in `app.config`.
# Skill helpers that genuinely need them import them as ordinary modules (via
# `from scripts.X import ...`), which runs through the real import system and is
# unaffected by this gate.
DEFAULT_AUTHORIZED_IMPORTS = [
    'skills',
    'scripts',
    'json',
    'pathlib',
    'sqlalchemy',
    'pandas',
    'rdkit',
    'numpy',
    'matplotlib',
    'seaborn',
    'scipy',
    'sklearn',
    'fuzzywuzzy',
    'Bio',
    'posixpath',
    'ntpath',
    'pybel',
    'requests',
    'openpyxl',
    'httpx',
    'pubchempy',
    'chembl_webresource_client',
    'admet_ai',
    'deepchem',
    'asyncio',
    'textwrap',
    "similarity_search",
]
AUTHORIZED_IMPORTS = sorted(set(BASE_BUILTIN_MODULES) | set(DEFAULT_AUTHORIZED_IMPORTS))


_warm_lock = threading.Lock()
_warmed = False

# Heavy libraries load native code and read their own data (fonts, caches, model files) the first
# time they are imported. Importing them here, outside the scope check, means the check never has
# to allow a library to go looking for itself, and the first call of a conversation is not the
# slow one. Every skill helper module is imported for the same reason: the first import writes
# bytecode next to the source, which the scope refuses.
_WARM_UP_MODULES = (
    "numpy",
    "pandas",
    "scipy",
    "sklearn",
    "matplotlib.pyplot",
    "seaborn",
    "openpyxl",
    "requests",
    "httpx",
    "rdkit.Chem",
    "rdkit.Chem.Draw",
    "rdkit.Chem.AllChem",
    "Bio",
    "sqlalchemy",
    "deepchem",
    "pubchempy",
)


def _warm_up() -> None:
    """Import the authorised libraries and skill helpers once per process, before any call is checked."""
    global _warmed
    if _warmed:
        return
    with _warm_lock:
        if _warmed:
            return
        import importlib
        import pkgutil

        for name in _WARM_UP_MODULES:
            try:
                importlib.import_module(name)
            except Exception as exc:  # noqa: BLE001 - an optional library may be absent
                logger.info("python_executor warm-up skipped %s: %s", name, type(exc).__name__)
        try:
            import scripts

            for module in pkgutil.iter_modules(scripts.__path__):
                try:
                    importlib.import_module(f"scripts.{module.name}")
                except Exception as exc:  # noqa: BLE001 - a helper with a missing dependency
                    logger.info("python_executor warm-up skipped scripts.%s: %s", module.name, type(exc).__name__)
        except Exception as exc:  # noqa: BLE001
            logger.info("python_executor warm-up skipped skill scripts: %s", type(exc).__name__)
        scope_native.install_pandas_guards()
        library_caches.configure()
        try:
            import mimetypes

            mimetypes.init()  # reads the system mime.types files once, here
        except Exception:  # noqa: BLE001 - best effort
            pass
        try:
            import threadpoolctl

            threadpoolctl.threadpool_info()
            from sklearn.utils.fixes import _get_threadpool_controller

            _get_threadpool_controller()
        except Exception:  # noqa: BLE001 - best effort
            pass
        _warmed = True


def _mode_requires_write(mode: str) -> bool:
    return any(flag in mode for flag in ("w", "a", "x", "+"))


def _refusal(code: str, policy, problems, *, ran: bool, recovery: str) -> Dict[str, Any]:
    """The result handed back when the scope refuses something.

    Args:
        code: the code that was submitted.
        policy: the conversation's ScopePolicy, for the description of what is allowed.
        problems: one message per refusal.
        ran: whether any of the code ran before the refusal.
        recovery: what to do next.
    """
    return {
        "ok": False,
        "error_type": "ScopeViolation",
        "error": "\n".join(f"- {item}" for item in problems),
        "allowed": policy.describe(),
        "ran": ran,
        "input_code": code,
        "recovery": recovery,
    }


def _build_execution_context(policy) -> Dict[str, Any]:
    """Values injected into the interpreter namespace on every call.

    Args:
        policy: this conversation's ScopePolicy, which every helper below defers to.

    Returns:
        ``output_root``, ``upload_root``, ``prepare_output_path``, ``input_path``,
        ``ensure_output_dir`` and the scoped ``open``, all bound to this conversation.
    """
    output_root = Path(policy.output_root)
    upload_root = Path(policy.upload_root)

    def ensure_output_dir(subfolder: str = "") -> str:
        return policy.output_dir(subfolder)

    def prepare_output_path(filename: str, subfolder: str = "") -> str:
        return policy.output_file(filename, subfolder)

    def input_path(name: str) -> str:
        """The absolute path of a file the conversation already has (an upload or an output)."""
        return policy.input_file(name)

    def scoped_open(
        file,
        mode: str = "r",
        buffering: int = -1,
        encoding: str | None = None,
        errors: str | None = None,
        newline: str | None = None,
        closefd: bool = True,
        opener=None,
    ):
        """``open``, restricted to this conversation's files.

        A bare name is looked for among the conversation's uploads, then its outputs, so
        ``open("candidates.csv")`` finds the upload the user just made. Writes land in the
        output folder only. Anything else raises ``ScopeViolation``.
        """
        if not isinstance(mode, str) or not mode:
            raise ValueError("open() mode must be a non-empty string.")
        if opener is not None:
            raise ValueError("Custom file openers are not supported in python_executor.")
        if isinstance(file, int):
            raise ValueError("open() of a file descriptor is not supported in python_executor.")

        text = os.fspath(file)
        candidate = Path(text)
        writing = _mode_requires_write(mode)

        if candidate.is_absolute():
            target = candidate
        elif writing:
            target = output_root / candidate
        else:
            found = policy.find_input(text)
            target = Path(found) if found else output_root / candidate

        resolved = policy.require(target, "write" if writing else "read", event="open")
        if writing:
            Path(resolved).parent.mkdir(parents=True, exist_ok=True)

        return builtins.open(
            resolved,
            mode=mode,
            buffering=buffering,
            encoding=encoding,
            errors=errors,
            newline=newline,
            closefd=closefd,
        )

    return {
        "user_id": policy.user_id,
        "conversation_id": policy.conversation_id,
        "output_root": str(output_root),
        "output_root_path": output_root,
        "upload_root": str(upload_root),
        "output_scope": policy.describe(),
        "ensure_output_dir": ensure_output_dir,
        "prepare_output_path": prepare_output_path,
        "input_path": input_path,
        "open": scoped_open,
        "Path": Path,
    }


@tool
def python_executor(code: str):
    """Execute Python code safely with restricted imports.

    Variables defined in previous executions are preserved and available in subsequent
    executions, providing persistent state across code blocks within the session.

    Files: this call may read and write only this conversation's output folder, and read the
    files the user uploaded to it and the skills. Nothing else on the machine is reachable, and
    a path outside that is refused. Build every path with the injected helpers:
    `prepare_output_path(filename, subfolder="")` for a file you write,
    `input_path(name)` for an uploaded or previously written file (it lists what exists when the
    name is wrong), `ensure_output_dir(subfolder="")` for a folder. Also injected: `user_id`,
    `conversation_id`, `output_root`, `output_root_path`, `upload_root`, `output_scope`.
    Processes, shell commands, pickles and connections to private addresses are not available.

    Args:
        code (str): The code to execute.

    Returns:
        The result of the execution.
    """
    ids = _scope_ids()
    if ids is None:
        return {
            "ok": False,
            "error_type": "NoScope",
            "error": "python_executor was called without a user and conversation, so there is no scope to run it in.",
            "input_code": code,
        }
    user_id, conversation_id = ids
    session_key = _session_key(user_id, conversation_id)
    policy = build_policy(user_id, conversation_id)
    enforcement = make_enforcement(policy)

    # Before running: what can be told from the text alone, all problems at once
    if PYTHON_SCOPE_ENFORCEMENT != "off":
        findings = scope_static.check_code(code, policy)
        if findings and PYTHON_SCOPE_ENFORCEMENT == "enforce":
            logger.warning("scope refused before running (user=%s conversation=%s)", user_id, conversation_id)
            problems = [
                f"line {item.line}: {item.problem}." + (f" {item.fix}" if item.fix else "")
                for item in findings
            ]
            return _refusal(
                code,
                policy,
                problems,
                ran=False,
                recovery=(
                    "Nothing was executed. Rewrite the code so every file path comes from "
                    "input_path(...) or prepare_output_path(...), then run it again."
                ),
            )
        if findings:
            logger.warning("scope would refuse: %s", scope_static.format_findings(findings))

    _warm_up()
    context = _build_execution_context(policy)
    before_figures = figure_capture.snapshot_open_figures() if FIGURE_AUTOSAVE else ()
    guard = None if mode_is_off(PYTHON_SCOPE_ENFORCEMENT) else (lambda work: run_enforced(enforcement, work))

    try:
        result = local_python_executor(
            code,
            AUTHORIZED_IMPORTS,
            variables=context,
            session_key=session_key,
            timeout=PYTHON_EXEC_TIMEOUT_SECONDS or None,
            run_guard=guard,
        )
    except ExecutionTimeout as exc:
        figure_capture.forget_session(session_key)
        return {
            "ok": False,
            "error_type": "ExecutionTimeout",
            "error": str(exc),
            "input_code": code,
            "recovery": (
                "The Python session was reset, so variables from before the "
                "timeout are gone. Split the work into smaller calls, narrow the "
                "query (for example a summary endpoint instead of a full "
                "traversal), pass an explicit timeout to network calls, and "
                "persist intermediate results to files under the output scope so "
                "progress survives."
            ),
        }
    except InterpreterError as exc:
        if enforcement.violations or "ScopeViolation" in str(exc):
            problems = [str(item) for item in enforcement.violations] or [str(exc)]
            return _refusal(
                code,
                policy,
                problems,
                ran=True,
                recovery=(
                    "The blocked operation did not happen, and the call stopped there; "
                    "variables assigned before it may exist. Rewrite it using "
                    "input_path(...) and prepare_output_path(...) for every file."
                ),
            )
        return {
            "ok": False,
            "error_type": "InterpreterError",
            "error": str(exc),
            "input_code": code,
            "authorized_imports": AUTHORIZED_IMPORTS,
        }

    if FIGURE_AUTOSAVE:
        saved = figure_capture.capture_unsaved_figures(
            session_key=session_key,
            before=before_figures,
            prepare_output_path=context["prepare_output_path"],
        )
        if saved:
            listing = "\n".join(f"- {path}" for path in saved)
            note = (
                "\n\n[figures] These figures were still unsaved, so they were "
                f"written to the output scope for you:\n{listing}\n"
                "Reference these paths, or call savefig yourself to control the "
                "filename and format."
            )
            result = (result if isinstance(result, str) else str(result or "")) + note

    if enforcement.violations:
        listing = "\n".join(f"- {item}" for item in enforcement.violations)
        result = (result if isinstance(result, str) else str(result or "")) + (
            "\n\n[scope] The call finished, but these operations were blocked and did not "
            f"happen:\n{listing}"
        )

    return _bound_output(result)


@tool
def reset_python_state():
    """Reset the Python execution state.

    This clears all variables and functions defined in previous executions,
    providing a clean slate for new code execution. Use this when you need
    to start fresh or clear accumulated state.

    Only the active conversation's interpreter is affected.

    Returns:
        str: Confirmation message.
    """
    ids = _scope_ids()
    if ids is None:
        return "No conversation is active, so there is no Python session to reset."
    session_key = _session_key(*ids)
    reset_executor_state(session_key)
    figure_capture.forget_session(session_key)
    return "Python execution state has been reset. All previous variables and functions have been cleared."


__all__ = ["AUTHORIZED_IMPORTS", "python_executor", "reset_python_state"]

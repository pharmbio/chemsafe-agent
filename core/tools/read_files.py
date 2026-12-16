from pathlib import Path
from typing import Optional

from langchain.tools import tool

from app.config import (
    READ_FILES_PREVIEW_HEAD_LINES,
    READ_FILES_PREVIEW_TAIL_LINES,
    READ_FILES_PREVIEW_THRESHOLD_CHARS,
)
from backend.utils.scope_policy import ScopeViolation, build_policy
from backend.utils.skill_paths import SKILLS_DIR, find_skill_files

# Machine-generated or record-structured content; reading one end to end is almost
# never how you get the answer out.
_STRUCTURED_KINDS = {
    ".csv": "CSV (delimited records)",
    ".tsv": "TSV (delimited records)",
    ".json": "JSON",
    ".jsonl": "JSON Lines (one record per line)",
    ".ndjson": "JSON Lines (one record per line)",
    ".xml": "XML",
    ".html": "HTML",
    ".htm": "HTML",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".sql": "SQL dump",
    ".log": "log file",
    ".sdf": "SDF (chemical records)",
    ".smi": "SMILES list",
    ".mol": "MOL (chemical structure)",
    ".pdb": "PDB (structure)",
    ".fasta": "FASTA sequences",
    ".parquet": "Parquet (binary, columnar)",
    ".pkl": "pickled Python object (binary)",
    ".xlsx": "Excel workbook (binary)",
    ".xlsm": "Excel workbook (binary)",
    ".xls": "Excel workbook (binary, legacy)",
    ".ods": "OpenDocument spreadsheet (binary)",
}

# Binary tables `read_files` renders as CSV text rather than refusing. They are records like
# any CSV, so rendering them is what makes an uploaded workbook readable at all: reading one
# as UTF-8 text can only ever fail.
_WORKBOOK_SUFFIXES = {".xlsx", ".xlsm", ".xls", ".ods"}
_TABULAR_SUFFIXES = _WORKBOOK_SUFFIXES | {".parquet"}


def _resolve_file_path(file_path: str) -> Path:
    """Find the file a path names, and refuse one outside what the agent may read.

    The same policy as `python_executor` decides: this conversation's uploads and outputs, and
    the skills. The repository, `.env`, other conversations and the rest of the machine are not
    readable here, whatever the path looks like.
    """
    policy = build_policy()
    text = str(file_path).strip()
    if not text:
        raise ValueError("file_path is empty.")
    candidate = Path(text).expanduser() if text.startswith("~") else Path(text)

    if candidate.is_absolute():
        target = candidate
    else:
        target = _resolve_relative_path(candidate, policy)
    try:
        resolved = policy.require(target, "read", event="read_files", system=False)
    except ScopeViolation as exc:
        raise PermissionError(str(exc)) from exc
    resolved_path = Path(resolved)
    if not resolved_path.exists():
        raise FileNotFoundError(text)
    return resolved_path


def _resolve_relative_path(candidate: Path, policy) -> Path:
    """Resolve a relative path against the skills, then the conversation's own files."""
    matches = find_skill_files(candidate)
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        owners = ", ".join(f"{match.relative_to(SKILLS_DIR).parts[0]}/{candidate}" for match in matches)
        raise ValueError(
            f"{candidate} matches several skills. Qualify it with the skill name: {owners}"
        )

    found = policy.find_input(str(candidate))
    if found:
        return Path(found)
    raise FileNotFoundError(str(candidate))


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def _table_as_text(path: Path) -> str:
    """Render a workbook or Parquet table as CSV text.

    Every sheet of a workbook is kept, each (even a lone one) under a
    `--- sheet: <name> (R rows x C columns) ---` line, so an `offset`/`limit` read can land
    in any of them. Cells are read as stored values, never as formulas.
    """
    import pandas as pd

    if path.suffix.lower() == ".parquet":
        sheets = {"": pd.read_parquet(path)}
    else:
        sheets = pd.read_excel(path, sheet_name=None)

    blocks = []
    for name, frame in sheets.items():
        body = frame.to_csv(index=False).rstrip("\n")
        if name:  # a workbook sheet; a Parquet table has no name
            rows, columns = frame.shape
            body = f"--- sheet: {name} ({rows:,} rows x {columns:,} columns) ---\n{body}"
        blocks.append(body)
    return "\n\n".join(blocks) + "\n"


def _describe_kind(path: Path) -> str:
    return _STRUCTURED_KINDS.get(path.suffix.lower(), "")


def _slice_lines(text: str, offset: int, limit: Optional[int]) -> str:
    """Return an explicitly requested line range, 1-indexed and inclusive."""
    lines = text.splitlines()
    total = len(lines)
    start = max(1, offset) - 1
    if start >= total:
        return (
            f"[read_files] Requested offset {max(1, offset)} is past the end of "
            f"the file ({total:,} lines)."
        )
    end = total if limit is None else min(total, start + max(1, limit))
    body = "\n".join(lines[start:end])
    header = (
        f"[read_files] Lines {start + 1:,}-{end:,} of {total:,}."
        + ("" if end >= total else f" Continue with offset={end + 1}.")
    )
    return f"{header}\n\n{body}"


def _preview(path: Path, display_path: str, text: str) -> str:
    """Envelope for a file too large to hand over whole.

    States what the file is and how to get the rest, so the agent picks an access
    method deliberately instead of either flying blind or pulling megabytes of
    records into the transcript.
    """
    lines = text.splitlines()
    total = len(lines)
    head = lines[:READ_FILES_PREVIEW_HEAD_LINES]
    tail = lines[-READ_FILES_PREVIEW_TAIL_LINES:] if total > len(head) else []
    kind = _describe_kind(path)

    parts = [
        f"[read_files preview] {display_path}",
        f"Size: {len(text):,} characters · {total:,} lines"
        + (f" · looks like {kind}" if kind else ""),
        (
            f"Previewed rather than returned whole because it exceeds "
            f"{READ_FILES_PREVIEW_THRESHOLD_CHARS:,} characters."
        ),
        "",
        "To get what you actually need from it:",
        "- Derive the answer with code in `python_executor` (parse, filter, "
        "aggregate, then report the result or write it to a file). This is "
        "usually right for record-structured files and for anything feeding a "
        "report, table or figure — see the `data_inspection` skill.",
        "- Read one region closely with "
        "`read_files(file_path, offset=<first line>, limit=<line count>)`, which "
        "returns that range exactly and is not previewed.",
        "",
        f"--- first {len(head):,} lines ---",
        "\n".join(head),
    ]
    if tail:
        parts += [f"--- last {len(tail):,} lines (of {total:,}) ---", "\n".join(tail)]
    return "\n".join(parts)


@tool
def read_files(file_path: str, offset: int = 0, limit: Optional[int] = None):
    """Read a UTF-8 text file, optionally a specific line range.

    Reads only skills and this conversation's own files (uploads and outputs); a
    path anywhere else is refused. Accepts a skill-relative path such as
    `references/pubchem.md` or `cheminformatics/SKILL.md` (qualify it with the skill
    name, `<skill>/references/<file>.md`, when several skills share the file name),
    the name or relative path of an uploaded or generated file, or an absolute path
    to one of those.

    Spreadsheets (.xlsx, .xlsm, .xls, .ods) and Parquet tables are binary, but they
    are records like any CSV, so they are returned as CSV text, one block per sheet.

    Args:
        file_path: Path to read.
        offset: First line to return, 1-indexed. Omit to start at the beginning.
        limit: How many lines to return from `offset`. Omit for the rest.

    Large files are returned as a preview (metadata, head and tail) rather than
    in full; pass `offset`/`limit` to read any region exactly, or parse the file
    with `python_executor` when the answer depends on its contents as a whole.
    Skill files are always returned in full.
    """
    try:
        resolved_path = _resolve_file_path(file_path)
        if not resolved_path.is_file():
            return f"Error: {file_path} is not a file."
        if resolved_path.suffix.lower() in _TABULAR_SUFFIXES:
            try:
                text = _table_as_text(resolved_path)
            except ImportError:
                raise
            except Exception as exc:  # noqa: BLE001 - a damaged workbook is a tool result, not a crash
                return f"Error: {file_path} could not be parsed as a table: {exc}"
        else:
            text = resolved_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return f"Error: File {file_path} does not exist."
    except UnicodeDecodeError:
        # Must precede ValueError, which it subclasses, or this hint is never reached and the
        # agent is told only that byte 0x8b is not valid UTF-8.
        kind = _describe_kind(Path(file_path))
        hint = (
            f" It looks like {kind}; open it with `python_executor` using a "
            "library that understands the format."
            if kind
            else " Read it with `python_executor` if it is a binary format."
        )
        return f"Error: File {file_path} is not a UTF-8 text file.{hint}"
    except ImportError as exc:
        # A table format whose reader is not installed here (xlrd for .xls, odfpy for .ods).
        return f"Error: {file_path} cannot be read here: {exc}"
    except (PermissionError, ValueError) as exc:
        return f"Error: {exc}"
    except OSError as exc:
        return f"Error reading {file_path}: {exc}"

    # An explicit range is always honoured verbatim.
    if offset or limit is not None:
        return _slice_lines(text, offset, limit)

    # Skill instructions must arrive intact, whatever their size.
    if _is_relative_to(resolved_path, SKILLS_DIR):
        return text

    if len(text) > READ_FILES_PREVIEW_THRESHOLD_CHARS:
        return _preview(resolved_path, file_path, text)
    return text

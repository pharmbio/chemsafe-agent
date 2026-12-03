from __future__ import annotations

from typing import Any, Dict, Optional

from app.conversation_store import load_timeline, save_timeline
from app.state import UIState
from app.ui.chat_timeline import (
    export_timeline_snapshot,
    rebuild_from_plain_messages,
    rebuild_from_timeline_snapshot,
    reset_chat_messages,
)

TIMELINE_STATE_VERSION = 1

# Saves per thread since startup. A page following a run that another page
# started compares this with what it last loaded instead of re-reading the
# store every tick.
_revisions: Dict[str, int] = {}


def revision(thread_id: str) -> int:
    return _revisions.get(thread_id, 0)


async def _save(user_id: str, thread_id: str, state: UIState) -> None:
    await save_timeline(user_id, thread_id, serialize_timeline_state(state))
    _revisions[thread_id] = revision(thread_id) + 1


def serialize_timeline_state(state: UIState) -> Dict[str, Any]:
    return {
        "timeline_state_version": TIMELINE_STATE_VERSION,
        "timeline_snapshot": export_timeline_snapshot(state),
        "processed_message_ids": sorted(str(msg_id) for msg_id in state.processed_message_ids if msg_id),
        "processed_tools_ids": sorted(str(tool_id) for tool_id in state.processed_tools_ids if tool_id),
    }


def extract_timeline_snapshot(payload: Any) -> Any:
    if isinstance(payload, dict) and "timeline_snapshot" in payload:
        return payload["timeline_snapshot"]
    return payload


def restore_timeline_processing_state(state: UIState, payload: Any) -> None:
    """Restore the de-duplication sets that go with a snapshot.

    Without these a rebuilt timeline re-ingests messages it has already
    rendered, because "have I seen this message id" is the only thing stopping
    a replayed chunk from being appended twice.
    """
    if not isinstance(payload, dict) or "timeline_snapshot" not in payload:
        return
    state.processed_message_ids = {
        str(msg_id) for msg_id in (payload.get("processed_message_ids") or []) if msg_id
    }
    state.processed_tools_ids = {
        str(tool_id) for tool_id in (payload.get("processed_tools_ids") or []) if tool_id
    }


def apply_snapshot(state: UIState, payload: Any, *, live: bool = False) -> bool:
    """Rebuild ``state``'s timeline from a persisted payload.

    ``live`` is for a run still in flight elsewhere: its unfinished blocks keep
    their spinner rather than reading as done.
    """
    snapshot = extract_timeline_snapshot(payload)
    rebuilt = False
    if isinstance(snapshot, dict):
        rebuilt = rebuild_from_timeline_snapshot(state, snapshot, live=live)
    elif isinstance(snapshot, list):
        rebuild_from_plain_messages(state, snapshot)
        rebuilt = True
    if not rebuilt:
        reset_chat_messages(state)
    restore_timeline_processing_state(state, payload)
    return rebuilt


async def persist(thread_id: Optional[str], state: UIState) -> None:
    if not thread_id or not state.user_id:
        return
    await _save(state.user_id, thread_id, state)

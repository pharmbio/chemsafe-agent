'''The JSON and event-stream API the browser talks to.

Every route but sign-in and registration goes through `require_user`, and every route
that names a conversation goes through `_owned`, so a thread id taken from a URL is
checked against the database before anything is read or written.
'''

from __future__ import annotations

import asyncio
import csv
import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.config import (
    APP_DESCRIPTION,
    APP_TITLE,
    APP_VERSION,
    DEFAULT_CONVERSATION_TITLE,
    DOCS_URL,
    GITHUB_URL,
    MAX_UPLOAD_MB,
    PASSWORD_MIN_LENGTH,
    logger,
)
from app.conversation_store import (
    create_thread,
    delete_thread,
    ensure_blank_thread,
    load_threads,
    owns_thread,
)
from app.files import delete_thread_data, hash_file, list_upload_files, sanitize_filename
from app.web import payloads
from app.web.runs import APPROVE_TEXT, RUNS, RunRefused
from app.web.security import (
    AUTH_SERVICE,
    clear_session_cookie,
    optional_user,
    require_user,
    set_session_cookie,
)
from backend.auth.repository import UserRecord
from backend.utils.storage_paths import thread_data_root

API = APIRouter(prefix="/api")

# Served inline; everything else is an attachment. An agent can write an .html or .svg
# file, and rendering one on this origin would run its script with the user's session.
INLINE_TYPES = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
PREVIEW_ROWS = 100
PREVIEW_TEXT_CHARS = 20000


class Credentials(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=256)
    confirm: Optional[str] = Field(default=None, max_length=256)


class Message(BaseModel):
    text: str = Field(max_length=20000)


def _validate_password_strength(password: str) -> None:
    if len(password) < PASSWORD_MIN_LENGTH:
        raise ValueError(f"Password must be at least {PASSWORD_MIN_LENGTH} characters long")
    if password.isdigit() or password.isalpha():
        raise ValueError("Password must include both letters and numbers")


async def _owned(thread_id: str, user: UserRecord = Depends(require_user)) -> str:
    if not await owns_thread(str(user.id), thread_id):
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return thread_id


# --- Site ---------------------------------------------------------------------


@API.get("/config")
async def site_config() -> Dict[str, Any]:
    return {
        "title": APP_TITLE,
        "version": APP_VERSION,
        "description": APP_DESCRIPTION,
        "github_url": GITHUB_URL,
        "docs_url": DOCS_URL,
        "password_min_length": PASSWORD_MIN_LENGTH,
        "max_upload_mb": MAX_UPLOAD_MB,
    }


# --- Accounts -----------------------------------------------------------------


@API.get("/me")
async def me(request: Request) -> Dict[str, Any]:
    user = await optional_user(request)
    return {"signed_in": user is not None, "email": user.email if user else None}


@API.post("/auth/login")
async def login(body: Credentials, request: Request, response: Response) -> Dict[str, Any]:
    email, password = body.email.strip(), body.password
    if not email or not password:
        raise HTTPException(status_code=422, detail="Email and password are required.")
    try:
        user = await AUTH_SERVICE.login(email, password)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    token = await AUTH_SERVICE.create_session(user.id)
    set_session_cookie(request, response, token)
    thread = await ensure_blank_thread(str(user.id))
    return {"email": user.email, "thread_id": thread.thread_id}


@API.post("/auth/register")
async def register(body: Credentials) -> Dict[str, str]:
    email, password = body.email.strip(), body.password
    if not email or not password:
        raise HTTPException(status_code=422, detail="Email and password are required.")
    if password != (body.confirm or ""):
        raise HTTPException(status_code=422, detail="The two passwords do not match.")
    try:
        _validate_password_strength(password)
        await AUTH_SERVICE.register_user(email, password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"message": "Account created. An administrator has to approve it before you can sign in."}


@API.post("/auth/logout")
async def logout(request: Request, response: Response) -> Dict[str, bool]:
    from app.web.security import SESSION_COOKIE

    await AUTH_SERVICE.logout(request.cookies.get(SESSION_COOKIE))
    clear_session_cookie(response)
    return {"ok": True}


# --- Conversations ------------------------------------------------------------


def _thread_row(meta) -> Dict[str, Any]:
    return {
        "id": meta.thread_id,
        "title": meta.title,
        "created_at": meta.created_at,
        "updated_at": meta.updated_at,
        "running": RUNS.active(meta.thread_id) is not None,
    }


@API.get("/threads")
async def list_threads(user: UserRecord = Depends(require_user)) -> List[Dict[str, Any]]:
    return [_thread_row(meta) for meta in await load_threads(str(user.id))]


@API.post("/threads")
async def new_thread(user: UserRecord = Depends(require_user)) -> Dict[str, Any]:
    return _thread_row(await create_thread(str(user.id), DEFAULT_CONVERSATION_TITLE))


@API.get("/threads/{thread_id}")
async def get_thread(
    thread_id: str = Depends(_owned), user: UserRecord = Depends(require_user)
) -> Dict[str, Any]:
    return await RUNS.snapshot(str(user.id), thread_id)


@API.delete("/threads/{thread_id}")
async def remove_thread(
    thread_id: str = Depends(_owned), user: UserRecord = Depends(require_user)
) -> Dict[str, bool]:
    if RUNS.active(thread_id) is not None:
        raise HTTPException(status_code=409, detail="Stop the run before deleting this conversation.")
    await delete_thread(str(user.id), thread_id)
    delete_thread_data(str(user.id), thread_id)
    return {"ok": True}


# --- Runs ---------------------------------------------------------------------


async def _start(user: UserRecord, thread_id: str, text: str) -> Dict[str, bool]:
    try:
        await RUNS.start(str(user.id), thread_id, text)
    except RunRefused as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    return {"running": True}


@API.post("/threads/{thread_id}/messages", status_code=202)
async def send_message(
    body: Message, thread_id: str = Depends(_owned), user: UserRecord = Depends(require_user)
) -> Dict[str, bool]:
    return await _start(user, thread_id, body.text)


@API.post("/threads/{thread_id}/approve", status_code=202)
async def approve_plan(
    thread_id: str = Depends(_owned), user: UserRecord = Depends(require_user)
) -> Dict[str, bool]:
    state = await RUNS.load_state(str(user.id), thread_id)
    if state.pending_approval is None:
        raise HTTPException(status_code=409, detail="There is no plan waiting for approval.")
    return await _start(user, thread_id, APPROVE_TEXT)


@API.post("/threads/{thread_id}/stop")
async def stop_run(
    thread_id: str = Depends(_owned), user: UserRecord = Depends(require_user)
) -> Dict[str, bool]:
    return {"stopping": RUNS.stop(str(user.id), thread_id)}


@API.get("/threads/{thread_id}/events")
async def run_events(
    request: Request, thread_id: str = Depends(_owned), user: UserRecord = Depends(require_user)
) -> StreamingResponse:
    events = RUNS.events(str(user.id), thread_id)

    async def stream() -> AsyncIterator[str]:
        pending: Optional[asyncio.Future] = None
        try:
            while True:
                if pending is None:
                    pending = asyncio.ensure_future(events.__anext__())
                finished, _ = await asyncio.wait({pending}, timeout=15)
                if not finished:
                    # Proxies close an idle connection; a comment line keeps it open.
                    yield ": keep-alive\n\n"
                    continue
                try:
                    event = pending.result()
                except StopAsyncIteration:
                    return
                pending = None
                yield f"data: {json.dumps(event, default=str)}\n\n"
                if event.get("type") == "done":
                    return
        finally:
            # A client that went away cancels this task. The pending `__anext__` has to be
            # finished before the generator is closed: closing one that is still running
            # raises "asynchronous generator is already running". Shielded, because this
            # block itself runs under that cancellation.
            async def _release() -> None:
                if pending is not None:
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
                try:
                    await events.aclose()
                except RuntimeError:
                    pass

            await asyncio.shield(asyncio.ensure_future(_release()))

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )



# --- Files --------------------------------------------------------------------


@API.get("/threads/{thread_id}/files")
async def files(
    thread_id: str = Depends(_owned), user: UserRecord = Depends(require_user)
) -> List[Dict[str, Any]]:
    return payloads.list_files(str(user.id), thread_id)


@API.post("/threads/{thread_id}/uploads")
async def upload(
    thread_id: str = Depends(_owned),
    user: UserRecord = Depends(require_user),
    uploads: List[UploadFile] = File(...),
) -> Dict[str, Any]:
    user_id = str(user.id)
    limit = MAX_UPLOAD_MB * 1024 * 1024
    existing = {hash_file(path) for path in list_upload_files(thread_id, user_id=user_id)}
    root = thread_data_root(thread_id, user_id=user_id, create=True)
    saved: List[str] = []
    skipped: List[str] = []

    for item in uploads:
        original = Path(item.filename or "file").name
        stem, extension = Path(original).stem, Path(original).suffix
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        destination = root / f"{sanitize_filename(stem)}_{stamp}{extension}"
        size = 0
        digest = hashlib.md5()
        try:
            with open(destination, "wb") as handle:
                while chunk := await item.read(1024 * 1024):
                    size += len(chunk)
                    if size > limit:
                        raise HTTPException(
                            status_code=413,
                            detail=f"{original} is larger than the {MAX_UPLOAD_MB} MB limit.",
                        )
                    digest.update(chunk)
                    handle.write(chunk)
        except HTTPException:
            destination.unlink(missing_ok=True)
            raise
        if digest.hexdigest() in existing:
            # The same file twice would give the agents two paths to one set of data
            # and no way to know they match.
            destination.unlink(missing_ok=True)
            skipped.append(original)
            continue
        existing.add(digest.hexdigest())
        saved.append(original)

    return {"saved": saved, "skipped": skipped, "files": payloads.list_files(user_id, thread_id)}


@API.delete("/threads/{thread_id}/uploads")
async def clear_uploads(
    thread_id: str = Depends(_owned), user: UserRecord = Depends(require_user)
) -> List[Dict[str, Any]]:
    user_id = str(user.id)
    for path in list_upload_files(thread_id, user_id=user_id):
        path.unlink(missing_ok=True)
    shutil.rmtree(thread_data_root(thread_id, user_id=user_id, create=False), ignore_errors=True)
    return payloads.list_files(user_id, thread_id)


@API.delete("/threads/{thread_id}/uploads/file")
async def remove_upload(
    key: str, thread_id: str = Depends(_owned), user: UserRecord = Depends(require_user)
) -> List[Dict[str, Any]]:
    # Only uploads can be removed here; what the agents wrote is not the user's to edit.
    if not key.startswith(f"{payloads.DATA_LABEL}:"):
        raise HTTPException(status_code=403, detail="Only uploaded files can be removed.")
    path = payloads.resolve_file(str(user.id), thread_id, key)
    if path is None:
        raise HTTPException(status_code=404, detail="File not found.")
    path.unlink(missing_ok=True)
    return payloads.list_files(str(user.id), thread_id)


def _resolve(user: UserRecord, thread_id: str, key: str) -> Path:
    path = payloads.resolve_file(str(user.id), thread_id, key)
    if path is None:
        raise HTTPException(status_code=404, detail="File not found.")
    return path


@API.get("/threads/{thread_id}/file")
async def download(
    key: str,
    inline: bool = False,
    thread_id: str = Depends(_owned),
    user: UserRecord = Depends(require_user),
) -> FileResponse:
    path = _resolve(user, thread_id, key)
    disposition = "inline" if inline and path.suffix.lower() in INLINE_TYPES else "attachment"
    return FileResponse(
        path,
        filename=path.name,
        content_disposition_type=disposition,
        headers={"X-Content-Type-Options": "nosniff"},
    )


def _table_preview(path: Path) -> Dict[str, Any]:
    suffix = path.suffix.lower()
    rows: List[List[str]] = []
    if suffix == ".xlsx":
        from openpyxl import load_workbook

        workbook = load_workbook(path, read_only=True, data_only=True)
        sheet = workbook.worksheets[0]
        for row in sheet.iter_rows(max_row=PREVIEW_ROWS + 1, values_only=True):
            rows.append(["" if cell is None else str(cell) for cell in row])
        workbook.close()
        note = f"Sheet “{sheet.title}”"
    else:
        delimiter = "\t" if suffix == ".tsv" else ","
        with open(path, newline="", encoding="utf-8", errors="replace") as handle:
            for index, row in enumerate(csv.reader(handle, delimiter=delimiter)):
                rows.append(row)
                if index >= PREVIEW_ROWS:
                    break
        note = ""
    header, body = (rows[0], rows[1:]) if rows else ([], [])
    return {
        "type": "table",
        "columns": header,
        "rows": body[:PREVIEW_ROWS],
        "truncated": len(body) > PREVIEW_ROWS,
        "note": note,
    }


@API.get("/threads/{thread_id}/preview")
async def preview(
    key: str, thread_id: str = Depends(_owned), user: UserRecord = Depends(require_user)
) -> Dict[str, Any]:
    path = _resolve(user, thread_id, key)
    kind = next((row["kind"] for row in payloads.list_files(str(user.id), thread_id) if row["key"] == key), "binary")
    if kind == "table":
        try:
            return await asyncio.to_thread(_table_preview, path)
        except Exception as exc:  # noqa: BLE001 - a damaged file should not be a server error
            return {"type": "none", "message": f"Could not read this table: {exc}"}
    if kind == "text":
        with open(path, encoding="utf-8", errors="replace") as handle:
            text = handle.read(PREVIEW_TEXT_CHARS + 1)
        return {"type": "text", "text": text[:PREVIEW_TEXT_CHARS], "truncated": len(text) > PREVIEW_TEXT_CHARS}
    if kind == "image":
        return {"type": "image"}
    return {"type": "none", "message": "No preview for this file type. Download it to open it."}


__all__ = ["API"]

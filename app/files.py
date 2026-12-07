from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import List, Optional

from backend.utils.output_paths import remove_task_dir, safe_mtime
from backend.utils.storage_paths import thread_data_root


def sanitize_filename(name: str) -> str:
    return "".join(c for c in name if c.isalnum() or c in (" ", ".", "_", "-")).strip() or "file"


def hash_file(path: Path) -> str:
    hasher = hashlib.md5()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(8192), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def list_upload_files(thread_id: str, *, user_id: Optional[str]) -> List[Path]:
    root = thread_data_root(thread_id, user_id=user_id, create=False)
    if not root.exists():
        return []
    files = [path for path in root.rglob("*") if path.is_file()]
    files.sort(key=safe_mtime, reverse=True)
    return files


def delete_thread_data(user_id: Optional[str], thread_id: Optional[str]) -> None:
    if not user_id or not thread_id:
        return
    shutil.rmtree(thread_data_root(thread_id, user_id=user_id, create=False), ignore_errors=True)
    remove_task_dir(thread_id, user_id=user_id)

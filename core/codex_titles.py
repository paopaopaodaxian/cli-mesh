"""Read Codex sidebar names without modifying Codex state."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Dict, List, Optional, Tuple


def get_codex_sessions_dir() -> Path:
    env_dir = os.environ.get("CLI_MESH_CODEX_SESSIONS", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return (Path.home() / ".codex" / "sessions").resolve()


def get_codex_db_path(sessions_dir: Optional[Path] = None) -> Optional[Path]:
    env_db = os.environ.get("CLI_MESH_CODEX_DB", "").strip()
    if env_db:
        p = Path(env_db).expanduser().resolve()
        return p if p.is_file() else None
    sdir = Path(sessions_dir).expanduser().resolve() if sessions_dir else get_codex_sessions_dir()
    codex_root = sdir.parent
    if not codex_root.is_dir():
        return None
    candidates: List[Tuple[int, str, Path]] = []
    for p in codex_root.glob("state_*.sqlite"):
        if not p.is_file():
            continue
        m = re.match(r"^state_(\d+)\.sqlite$", p.name)
        ver = int(m.group(1)) if m else -1
        candidates.append((ver, p.name, p))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return candidates[0][2]


def _legacy_title(raw: str, max_len: int = 48) -> str:
    if not raw:
        return ""
    text = str(raw)
    marker = "## My request:"
    if marker in text:
        after = text.split(marker, 1)[1]
        lines = [ln.strip() for ln in after.splitlines() if ln.strip()]
        text = lines[0] if lines else ""
    else:
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        text = lines[0] if lines else ""
    text = text.replace("\\", "")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= max_len:
        return text
    return text[:max_len]


def _index_names(path: Path) -> Dict[str, str]:
    """The index is append-only. A writer may still be completing the last line."""
    names = {}
    try:
        with path.open("rb") as stream:
            for line in stream:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(entry, dict):
                    continue
                tid, name = entry.get("id"), entry.get("thread_name")
                if isinstance(tid, str) and tid and isinstance(name, str) and name.strip():
                    names[tid] = name.strip()
    except OSError:
        pass
    return names


def load(sessions_dir: Optional[Path] = None) -> Dict[str, str]:
    """Prefer threads.name, then the session index, then a cleaned prompt."""
    sessions = Path(sessions_dir).expanduser().resolve() if sessions_dir else get_codex_sessions_dir()
    db = get_codex_db_path(sessions)
    configured = os.environ.get("CLI_MESH_CODEX_DB", "").strip()
    root = Path(configured).expanduser().resolve().parent if configured else sessions.parent
    names = _index_names(root / "session_index.jsonl")
    if db is None:
        return names
    try:
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(threads)")}
            # Older clients have only title. Do not clip or unescape a real name.
            name_col = "name" if "name" in columns else "NULL"
            title_col = "title" if "title" in columns else "NULL"
            # Avoid fetching potentially long first prompts for already named threads.
            query = (
                f"SELECT id, {name_col}, CASE WHEN TRIM(COALESCE({name_col}, ''), "
                f"' ' || char(9,10,13)) = '' THEN {title_col} END FROM threads"
            )
            for tid, name, title in conn.execute(query):
                if not isinstance(tid, str) or not tid:
                    continue
                if isinstance(name, str) and name.strip():
                    names[tid] = name.strip()
                elif tid not in names and title:
                    names[tid] = _legacy_title(title)
    except sqlite3.Error:
        pass
    return names


def by_prefix(names: Dict[str, str]) -> Dict[str, str]:
    """Avoid guessing when two full thread IDs share a Mesh short ID."""
    result = {}
    for tid, title in names.items():
        prefix = tid[:12]
        result[prefix] = title if prefix not in result else ""
    return {key: title for key, title in result.items() if title}


def latest() -> Tuple[Optional[str], Optional[str]]:
    db = get_codex_db_path()
    if db is not None:
        try:
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
                row = conn.execute("SELECT id FROM threads ORDER BY updated_at DESC LIMIT 1").fetchone()
            if row and row[0]:
                tid = str(row[0])
                return "codex_" + tid[:12], load().get(tid) or None
        except sqlite3.Error:
            pass
    return None, None

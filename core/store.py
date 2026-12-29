"""CLI Mesh file-backed store (pure Python standard library)."""

from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from . import codex_titles, task_events

DEFAULT_MAX_LOG_BYTES = 2 * 1024 * 1024  # 2MB
TRUNCATE_HEAD_LINES = 200
TRUNCATE_TAIL_LINES = 800
TRUNCATE_MARKER = "[... 日志超过 2MB 已自动截断 ...]"

_PROCESS_LOCK = threading.RLock()
_CHANGE_LOCK = threading.Lock()
_CHANGE_SEQ = 0
_CHANGE_LISTENERS: List[Callable[[str], None]] = []


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(ts: Optional[str]) -> dt.datetime:
    if not ts:
        return dt.datetime.fromtimestamp(0, tz=dt.timezone.utc)
    s = ts.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(s)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc)
    except ValueError:
        return dt.datetime.fromtimestamp(0, tz=dt.timezone.utc)


def get_home() -> Path:
    env_home = os.environ.get("CLI_MESH_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve()
    return (Path.home() / ".cli-mesh").resolve()


def _sessions_root(home: Optional[Path] = None) -> Path:
    return (home or get_home()) / "sessions"


def _session_dir(session_id: str, home: Optional[Path] = None) -> Path:
    return _sessions_root(home) / _safe_id(session_id)


def _canvas_dir(session_id: str, canvas_id: str, home: Optional[Path] = None) -> Path:
    return _session_dir(session_id, home) / "canvases" / _safe_id(canvas_id)


def _node_dir(
    session_id: str, canvas_id: str, node_id: str, home: Optional[Path] = None
) -> Path:
    return _canvas_dir(session_id, canvas_id, home) / "nodes" / _safe_id(node_id)


def _safe_id(raw: str) -> str:
    if not raw or "/" in raw or "\\" in raw or raw in (".", ".."):
        raise ValueError(f"Invalid identifier: {raw!r}")
    return raw


def _gen_id(prefix: str) -> str:
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"{prefix}_{stamp}_{uuid.uuid4().hex[:6]}"


def register_change_listener(cb: Callable[[str], None]) -> None:
    with _CHANGE_LOCK:
        if cb not in _CHANGE_LISTENERS:
            _CHANGE_LISTENERS.append(cb)


def unregister_change_listener(cb: Callable[[str], None]) -> None:
    with _CHANGE_LOCK:
        if cb in _CHANGE_LISTENERS:
            _CHANGE_LISTENERS.remove(cb)


def get_change_seq() -> int:
    with _CHANGE_LOCK:
        return _CHANGE_SEQ


def notify_change(reason: str = "update") -> None:
    global _CHANGE_SEQ
    with _CHANGE_LOCK:
        _CHANGE_SEQ += 1
        listeners = list(_CHANGE_LISTENERS)
    for cb in listeners:
        try:
            cb(reason)
        except Exception:
            pass


@contextlib.contextmanager
def _file_lock(lock_path: Path) -> Iterator[None]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with _PROCESS_LOCK:
        with open(lock_path, "a+", encoding="utf-8") as fp:
            fcntl.flock(fp.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fp.fileno(), fcntl.LOCK_UN)


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=".tmp_", suffix=".json", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            fp.write(payload)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tmp_name, path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def _read_json(path: Path) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as fp:
        return json.load(fp)


def _touch_session_and_canvas(
    session_id: str, canvas_id: Optional[str] = None, now: Optional[str] = None
) -> None:
    ts = now or utc_now_iso()
    s_json = _session_dir(session_id) / "session.json"
    if s_json.exists():
        data = _read_json(s_json)
        data["updated_at"] = ts
        _atomic_write_json(s_json, data)
    if canvas_id:
        c_json = _canvas_dir(session_id, canvas_id) / "canvas.json"
        if c_json.exists():
            cdata = _read_json(c_json)
            cdata["updated_at"] = ts
            _atomic_write_json(c_json, cdata)


_INITIATOR_ALIASES: Dict[str, str] = {
    "antigravity": "Antigravity",
    "agy": "Antigravity",
    "codex": "Codex",
    "kimi": "Kimi",
    "kimicli": "Kimi",
    "kimicode": "Kimi",
    "claude": "Claude Code",
    "claudecode": "Claude Code",
    "qwen": "Qwen",
    "gemini": "Gemini",
    "shell": "Shell",
}


def normalize_initiator(name: str) -> str:
    """Normalize initiator display name (case/hyphen/underscore insensitive)."""
    raw = (name or "").strip()
    if not raw:
        return "unknown"
    key = raw.lower().replace("-", "").replace("_", "").replace(" ", "")
    return _INITIATOR_ALIASES.get(key, raw)


_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_PREFIXED_SID_RE = re.compile(r"^(agy|codex|claude)_(.+)$", re.IGNORECASE)
_INITIATOR_SID_PREFIX: Dict[str, str] = {
    "Antigravity": "agy",
    "Codex": "codex",
    "Claude Code": "claude",
}


def normalize_session_id(
    session_id: Optional[str], initiator: str = ""
) -> Optional[str]:
    """Normalize explicit session_id to match agy_sync/codex_sync unified IDs."""
    raw = (session_id or "").strip()
    if not raw or raw.lower() == "auto":
        return None
    m_pref = _PREFIXED_SID_RE.match(raw)
    if m_pref:
        prefix = m_pref.group(1).lower()
        suffix = m_pref.group(2)
        if len(suffix) > 12:
            return f"{prefix}_{suffix[:12]}"
        return f"{prefix}_{suffix}"
    if _UUID_RE.match(raw):
        norm_init = normalize_initiator(initiator)
        prefix = _INITIATOR_SID_PREFIX.get(norm_init)
        if prefix:
            return f"{prefix}_{raw[:12]}"
        return raw
    return raw


def infer_active_session_from_db(
    initiator: str,
) -> Tuple[Optional[str], Optional[str]]:
    """Read-only lookup of the currently active top-level session from local IDE/CLI SQLite DB."""
    norm = normalize_initiator(initiator)
    if norm == "Antigravity":
        env_db = os.environ.get("CLI_MESH_AGY_DB", "").strip()
        db_path = (
            Path(env_db).expanduser().resolve()
            if env_db
            else (
                Path.home()
                / ".gemini"
                / "antigravity"
                / "conversation_summaries.db"
            ).resolve()
        )
        if not db_path.is_file():
            return None, None
        conn: Optional[sqlite3.Connection] = None
        try:
            uri = f"{db_path.as_uri()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=1.0)
            row = conn.execute(
                "SELECT conversation_id, title FROM conversation_summaries "
                "WHERE (parent_conversation_id = '' OR parent_conversation_id IS NULL) "
                "AND not_fully_idle != 0 "
                "ORDER BY last_modified_time DESC LIMIT 1"
            ).fetchone()
            if not row:
                row = conn.execute(
                    "SELECT conversation_id, title FROM conversation_summaries "
                    "WHERE (parent_conversation_id = '' OR parent_conversation_id IS NULL) "
                    "ORDER BY last_modified_time DESC LIMIT 1"
                ).fetchone()
            if row and row[0]:
                conv_id = str(row[0]).strip()
                title = str(row[1] or "").strip() if len(row) > 1 else ""
                if conv_id:
                    return f"agy_{conv_id[:12]}", (title or None)
        except Exception:
            return None, None
        finally:
            if conn is not None:
                with contextlib.suppress(Exception):
                    conn.close()
        return None, None

    if norm == "Codex":
        return codex_titles.latest()

    return None, None


def lookup_client_title(session_id: str) -> Optional[str]:
    """Read-only lookup of a session's real title from Antigravity or Codex SQLite DB."""
    sid = (session_id or "").strip()
    if not sid:
        return None

    if sid.startswith("agy_"):
        prefix = sid[4:16].strip()
        if not prefix:
            return None
        env_db = os.environ.get("CLI_MESH_AGY_DB", "").strip()
        db_path = (
            Path(env_db).expanduser().resolve()
            if env_db
            else (
                Path.home()
                / ".gemini"
                / "antigravity"
                / "conversation_summaries.db"
            ).resolve()
        )
        if not db_path.is_file():
            return None
        conn: Optional[sqlite3.Connection] = None
        try:
            uri = f"{db_path.as_uri()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=1.0)
            row = conn.execute(
                "SELECT title FROM conversation_summaries "
                "WHERE substr(conversation_id, 1, ?) = ? LIMIT 1",
                (len(prefix), prefix),
            ).fetchone()
            if row and row[0]:
                title = str(row[0]).strip()
                if title:
                    return title
        except Exception:
            return None
        finally:
            if conn is not None:
                with contextlib.suppress(Exception):
                    conn.close()
        return None

    if sid.startswith("codex_"):
        return codex_titles.by_prefix(codex_titles.load()).get(sid[6:18])

    return None


def merge_session_into(source_session_id: str, target_session_id: str) -> Dict[str, Any]:
    """Merge all canvases from source_session_id into target_session_id."""
    src_sid = _safe_id(source_session_id)
    dst_sid = _safe_id(target_session_id)
    if src_sid == dst_sid:
        return {"ok": False, "error": "source and target session_id are identical"}

    src_dir = _session_dir(src_sid)
    dst_dir = _session_dir(dst_sid)
    if not (src_dir / "session.json").exists():
        return {"ok": False, "error": f"source session not found: {src_sid}"}
    if not (dst_dir / "session.json").exists():
        return {"ok": False, "error": f"target session not found: {dst_sid}"}

    first_sid, second_sid = sorted((src_sid, dst_sid))
    moved_canvases = 0
    moved_nodes = 0
    moved_canvas_ids: List[str] = []

    with _file_lock(_session_dir(first_sid) / ".lock"), _file_lock(
        _session_dir(second_sid) / ".lock"
    ):
        if not (src_dir / "session.json").exists():
            return {"ok": False, "error": f"source session not found: {src_sid}"}
        if not (dst_dir / "session.json").exists():
            return {"ok": False, "error": f"target session not found: {dst_sid}"}

        src_canvases_dir = src_dir / "canvases"
        dst_canvases_dir = dst_dir / "canvases"
        canvas_dirs: List[Path] = []
        if src_canvases_dir.exists():
            for cdir in sorted(src_canvases_dir.iterdir()):
                if not cdir.is_dir() or not (cdir / "canvas.json").exists():
                    continue
                nodes_dir = cdir / "nodes"
                if nodes_dir.exists():
                    for ndir in nodes_dir.iterdir():
                        mfile = ndir / "meta.json"
                        if ndir.is_dir() and mfile.exists():
                            try:
                                if _read_json(mfile).get("status") in ("queued", "running", "review"):
                                    return {
                                        "ok": False,
                                        "error": "source session has running nodes",
                                    }
                            except Exception:
                                pass
                canvas_dirs.append(cdir)

        dst_canvases_dir.mkdir(parents=True, exist_ok=True)
        for cdir in canvas_dirs:
            orig_cid = cdir.name
            new_cid = orig_cid
            dst_cdir = dst_canvases_dir / new_cid
            while dst_cdir.exists():
                new_cid = f"{orig_cid}_{uuid.uuid4().hex[:6]}"
                dst_cdir = dst_canvases_dir / new_cid

            shutil.move(str(cdir), str(dst_cdir))
            cfile = dst_cdir / "canvas.json"
            if cfile.exists():
                cdata = _read_json(cfile)
                cdata["session_id"] = dst_sid
                if new_cid != orig_cid:
                    cdata["canvas_id"] = new_cid
                _atomic_write_json(cfile, cdata)

            nodes_dir = dst_cdir / "nodes"
            if nodes_dir.exists():
                for ndir in nodes_dir.iterdir():
                    mfile = ndir / "meta.json"
                    if ndir.is_dir() and mfile.exists():
                        nmeta = _read_json(mfile)
                        nmeta["session_id"] = dst_sid
                        if new_cid != orig_cid:
                            nmeta["canvas_id"] = new_cid
                        _atomic_write_json(mfile, nmeta)
                        moved_nodes += 1

            moved_canvases += 1
            moved_canvas_ids.append(new_cid)

        now = utc_now_iso()
        dst_sfile = dst_dir / "session.json"
        dst_sdata = _read_json(dst_sfile)
        dst_sdata["updated_at"] = now
        _atomic_write_json(dst_sfile, dst_sdata)

        # Remove source session metadata and canvases while holding locks
        with contextlib.suppress(OSError):
            (src_dir / "session.json").unlink()
        if src_canvases_dir.exists():
            shutil.rmtree(src_canvases_dir, ignore_errors=True)

    # Clean up remaining empty source directory (including its .lock) after releasing lock
    shutil.rmtree(src_dir, ignore_errors=True)
    notify_change("merge")
    return {
        "ok": True,
        "source_session_id": src_sid,
        "target_session_id": dst_sid,
        "moved_canvases": moved_canvases,
        "moved_nodes": moved_nodes,
        "canvas_ids": moved_canvas_ids,
    }


def resolve_auto_session_context(initiator: str = "") -> Tuple[Optional[str], Optional[str]]:
    """Resolve unified (session_id, initiator) from ambient CLI/IDE environment vars."""
    requested = normalize_initiator(initiator)
    agy_id = os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    if agy_id and requested != "Codex":
        return f"agy_{agy_id[:12]}", "Antigravity"
    codex_id = (
        os.environ.get("CODEX_THREAD_ID", "").strip()
        or os.environ.get("CODEX_SESSION_ID", "").strip()
    )
    if codex_id and requested != "Antigravity":
        return f"codex_{codex_id[:12]}", "Codex"
    claude_id = os.environ.get("CLAUDE_SESSION_ID", "").strip()
    if claude_id and requested not in ("Codex", "Antigravity"):
        return f"claude_{claude_id[:12]}", "Claude Code"
    return None, None


def create_or_get_session(
    session_id: Optional[str] = None,
    title: str = "",
    initiator: str = "unknown",
) -> Dict[str, Any]:
    sid = _safe_id(session_id) if session_id else _gen_id("sess")
    norm_initiator = normalize_initiator(initiator or "unknown")
    sdir = _session_dir(sid)
    sfile = sdir / "session.json"
    lock_file = sdir / ".lock"
    with _file_lock(lock_file):
        if sfile.exists():
            existing = _read_json(sfile)
            # Never overwrite custom_title
            if existing.get("custom_title"):
                return existing
            return existing
        now = utc_now_iso()
        data = {
            "session_id": sid,
            "title": title or sid,
            "initiator": norm_initiator,
            "pinned": False,
            "custom_title": False,
            "created_at": now,
            "updated_at": now,
        }
        (sdir / "canvases").mkdir(parents=True, exist_ok=True)
        _atomic_write_json(sfile, data)
    notify_change("session_created")
    return data


def rename_session(session_id: str, title: str) -> Dict[str, Any]:
    sid = _safe_id(session_id)
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("Title cannot be empty")
    sdir = _session_dir(sid)
    sfile = sdir / "session.json"
    if not sfile.exists():
        raise FileNotFoundError(f"Session not found: {sid}")

    with _file_lock(sdir / ".lock"):
        sdata = _read_json(sfile)
        sdata["title"] = clean_title
        sdata["custom_title"] = True
        sdata["updated_at"] = utc_now_iso()
        _atomic_write_json(sfile, sdata)
    notify_change("rename")
    return sdata


def open_board(session, name="", canvas_id=None):
    """Default CLI/MCP dispatches share a stable ID. Explicit IDs remain isolated."""
    sid = session["session_id"]
    if not canvas_id and (session["initiator"] in ("Codex", "Antigravity")
                          or sid.startswith(("codex_", "agy_"))):
        canvas_id = "main"
        name = session.get("title") or name
    return create_canvas(sid, name or "默认画布", canvas_id=canvas_id)


def dispatch_canvas_id(session_id, canvas_id):
    if canvas_id:
        return canvas_id
    session = _read_json(_session_dir(_safe_id(session_id)) / "session.json")
    if session.get("initiator") not in ("Codex", "Antigravity") and not session_id.startswith(("codex_", "agy_")):
        raise ValueError("请指定 canvas_id")
    return open_board(session)["canvas_id"]


def create_canvas(
    session_id: str,
    name: str,
    canvas_id: Optional[str] = None,
) -> Dict[str, Any]:
    sid = _safe_id(session_id)
    cid = _safe_id(canvas_id) if canvas_id else _gen_id("cvs")
    sdir = _session_dir(sid)
    sfile = sdir / "session.json"
    if not sfile.exists():
        raise FileNotFoundError(f"Session not found: {sid}")

    cdir = _canvas_dir(sid, cid)
    cfile = cdir / "canvas.json"
    with _file_lock(sdir / ".lock"):
        if cfile.exists():
            return _read_json(cfile)
        now = utc_now_iso()
        data = {
            "canvas_id": cid,
            "session_id": sid,
            "name": name or cid,
            "created_at": now,
            "updated_at": now,
        }
        (cdir / "nodes").mkdir(parents=True, exist_ok=True)
        _atomic_write_json(cfile, data)
        _touch_session_and_canvas(sid, None, now)
    notify_change("canvas_created")
    return data


def create_node(
    session_id: str,
    canvas_id: str,
    parent_ids: Optional[List[str]] = None,
    cli: str = "shell",
    label: str = "",
    prompt: str = "",
    command: str = "",
    cwd: str = "",
    layer: Optional[int] = None,
    status: str = "queued",
    node_id: Optional[str] = None,
    artifacts: Optional[List[str]] = None,
    reuse_root: bool = False,
    batch_fingerprint: Optional[str] = None,
) -> Dict[str, Any]:
    sid = _safe_id(session_id)
    cid = _safe_id(canvas_id)
    nid = _safe_id(node_id) if node_id else _gen_id("node")
    cdir = _canvas_dir(sid, cid)
    if not (cdir / "canvas.json").exists():
        raise FileNotFoundError(f"Canvas not found: {sid}/{cid}")

    parents = [p for p in (parent_ids or []) if p]
    with _file_lock(_session_dir(sid) / ".lock"):
        if layer is None:
            parent_layers: List[int] = []
            for pid in parents:
                pmeta = _node_dir(sid, cid, pid) / "meta.json"
                if pmeta.exists():
                    try:
                        parent_layers.append(int(_read_json(pmeta).get("layer", 0)))
                    except Exception:
                        pass
            computed_layer = (max(parent_layers) + 1) if parent_layers else 0
        else:
            computed_layer = int(layer)

        ndir = _node_dir(sid, cid, nid)
        if (ndir / "meta.json").is_file():
            if reuse_root:
                existing = _read_json(ndir / "meta.json")
                if (not existing.get("run_id") and not existing.get("command")
                        and not existing.get("parent_ids") and not existing.get("layer")
                        and normalize_initiator(existing.get("cli")) == normalize_initiator(cli)):
                    return existing
            raise ValueError(f"节点已存在，请使用重跑：{nid}")
        ndir.mkdir(parents=True, exist_ok=True)
        now = utc_now_iso()
        meta: Dict[str, Any] = {
            "node_id": nid,
            "session_id": sid,
            "canvas_id": cid,
            "parent_ids": parents,
            "layer": computed_layer,
            "cli": cli or "shell",
            "label": label or nid,
            "prompt": prompt or "",
            "command": command or "",
            "cwd": cwd or os.getcwd(),
            "status": status or "queued",
            "exit_code": None,
            "duration_sec": None,
            "artifacts": list(artifacts or []),
            "log_truncated": False,
            "log_pruned": False,
            "log_bytes": 0,
            "created_at": now,
            "started_at": now if status == "running" else None,
            "ended_at": now if status in ("done", "failed") else None,
            "updated_at": now,
        }
        if batch_fingerprint:
            meta["batch_fingerprint"] = batch_fingerprint
        _atomic_write_json(ndir / "meta.json", meta)
        log_path = ndir / "output.log"
        if not log_path.exists():
            log_path.write_text("", encoding="utf-8")
        _touch_session_and_canvas(sid, cid, now)
    notify_change("node_created")
    return meta


def get_node(session_id: str, canvas_id: str, node_id: str) -> Dict[str, Any]:
    ndir = _node_dir(session_id, canvas_id, node_id)
    meta_path = ndir / "meta.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"Node not found: {session_id}/{canvas_id}/{node_id}")
    meta = _read_json(meta_path)
    log_path = ndir / "output.log"
    if log_path.exists():
        meta["log_bytes"] = log_path.stat().st_size
    return meta


def update_node(
    session_id: str, canvas_id: str, node_id: str, **fields: Any
) -> Dict[str, Any]:
    sid = _safe_id(session_id)
    cid = _safe_id(canvas_id)
    nid = _safe_id(node_id)
    ndir = _node_dir(sid, cid, nid)
    meta_path = ndir / "meta.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"Node not found: {sid}/{cid}/{nid}")

    with _file_lock(_session_dir(sid) / ".lock"):
        meta = _read_json(meta_path)
        now = utc_now_iso()
        for k, v in fields.items():
            meta[k] = v
        meta["updated_at"] = now
        log_path = ndir / "output.log"
        if log_path.exists():
            meta["log_bytes"] = log_path.stat().st_size
        _atomic_write_json(meta_path, meta)
        _touch_session_and_canvas(sid, cid, now)
    if "status" in fields:
        task_events.signal(_canvas_dir(sid, cid))
    notify_change("node_updated")
    return meta


def clear_log(session_id: str, canvas_id: str, node_id: str) -> None:
    sid = _safe_id(session_id)
    cid = _safe_id(canvas_id)
    nid = _safe_id(node_id)
    ndir = _node_dir(sid, cid, nid)
    meta_path = ndir / "meta.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"Node not found: {sid}/{cid}/{nid}")
    with _file_lock(_session_dir(sid) / ".lock"):
        (ndir / "output.log").write_text("", encoding="utf-8")
        meta = _read_json(meta_path)
        now = utc_now_iso()
        meta["log_truncated"] = False
        meta["log_pruned"] = False
        meta["log_bytes"] = 0
        meta["updated_at"] = now
        _atomic_write_json(meta_path, meta)
        _touch_session_and_canvas(sid, cid, now)
    notify_change("log_cleared")


def _truncate_log_file(log_path: Path) -> int:
    text = log_path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    # Strip existing marker(s) if previously truncated so we keep original head + latest tail
    cleaned: List[str] = [ln for ln in lines if ln != TRUNCATE_MARKER]
    head = cleaned[:TRUNCATE_HEAD_LINES]
    tail = cleaned[-TRUNCATE_TAIL_LINES:] if len(cleaned) > TRUNCATE_HEAD_LINES else []
    new_lines = head + [TRUNCATE_MARKER] + tail
    new_text = "\n".join(new_lines) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=".tmp_log_", suffix=".log", dir=str(log_path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            fp.write(new_text)
            fp.flush()
        os.replace(tmp_name, log_path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise
    return log_path.stat().st_size


def append_log(
    session_id: str,
    canvas_id: str,
    node_id: str,
    line: str,
    max_bytes: int = DEFAULT_MAX_LOG_BYTES,
) -> Dict[str, Any]:
    sid = _safe_id(session_id)
    cid = _safe_id(canvas_id)
    nid = _safe_id(node_id)
    ndir = _node_dir(sid, cid, nid)
    meta_path = ndir / "meta.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"Node not found: {sid}/{cid}/{nid}")
    log_path = ndir / "output.log"

    text = line if line.endswith("\n") else line + "\n"
    truncated = False
    with _file_lock(ndir / ".log.lock"):
        with open(log_path, "a", encoding="utf-8") as fp:
            fp.write(text)
            fp.flush()
        size = log_path.stat().st_size
        if size > max_bytes:
            size = _truncate_log_file(log_path)
            truncated = True

    if truncated:
        with _file_lock(_session_dir(sid) / ".lock"):
            meta = _read_json(meta_path)
            meta["log_truncated"] = True
            meta["log_bytes"] = size
            meta["updated_at"] = utc_now_iso()
            _atomic_write_json(meta_path, meta)

    notify_change("log_appended")
    return {"log_bytes": size, "log_truncated": truncated}


def _find_raw_uuid_alias_dirs(
    target_session_id: str, home: Optional[Path] = None
) -> List[Path]:
    """Return raw UUID session directories whose 12-char prefix matches agy_<12>."""
    if (
        not target_session_id
        or not target_session_id.startswith("agy_")
        or len(target_session_id) != 16
    ):
        return []
    prefix12 = target_session_id[4:].lower()
    root = _sessions_root(home)
    if not root.exists():
        return []
    matches: List[Path] = []
    for entry in sorted(root.iterdir()):
        if (
            entry.is_dir()
            and _UUID_RE.match(entry.name)
            and entry.name.lower().startswith(prefix12)
        ):
            matches.append(entry)
    return matches


def resolve_effective_session_id(
    session_id: str, canvas_id: str, home: Optional[Path] = None
) -> str:
    """Resolve canvas owner session_id, falling back to raw UUID alias dirs if needed."""
    sid = _safe_id(session_id)
    cid = _safe_id(canvas_id)
    if _canvas_dir(sid, cid, home).exists():
        return sid
    if _UUID_RE.fullmatch(sid):
        # new-canvas normalizes raw client UUIDs. Match only a unique canvas.
        candidates = [f"{prefix}_{sid[:12]}" for prefix in _INITIATOR_SID_PREFIX.values()]
        matches = [name for name in candidates if _canvas_dir(name, cid, home).exists()]
        if len(matches) > 1:
            raise ValueError("存在多个同名画布，请使用建画布返回的 session_id")
        if matches:
            return matches[0]
    for alias_dir in _find_raw_uuid_alias_dirs(sid, home):
        if (alias_dir / "canvases" / cid).exists():
            return alias_dir.name
    return sid


def _normalize_artifact_path(raw: str, cwd: str = "") -> str:
    p = str(raw or "").strip()
    if not p:
        return ""
    expanded = os.path.expanduser(p)
    if os.path.isabs(expanded):
        return os.path.realpath(expanded)
    base = os.path.expanduser(cwd.strip()) if cwd and cwd.strip() else os.getcwd()
    return os.path.realpath(os.path.join(base, expanded))


def _is_pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def reap_stale_running_nodes() -> int:
    """Detect running nodes whose recorded PID has exited and transition them to failed."""
    root = _sessions_root()
    if not root.exists():
        return 0

    reaped = 0
    for sdir in root.iterdir():
        if not sdir.is_dir():
            continue
        canvases_dir = sdir / "canvases"
        if not canvases_dir.exists():
            continue
        sid = sdir.name
        for cdir in canvases_dir.iterdir():
            if not cdir.is_dir():
                continue
            nodes_dir = cdir / "nodes"
            if not nodes_dir.exists():
                continue
            cid = cdir.name
            for ndir in nodes_dir.iterdir():
                mfile = ndir / "meta.json"
                if not ndir.is_dir() or not mfile.exists():
                    continue
                try:
                    nmeta = _read_json(mfile)
                except Exception:
                    continue
                if nmeta.get("status") not in ("running", "queued"):
                    continue
                # The CLI can exit while its owner is still verifying the result.
                pid = nmeta.get("worker_pid") or nmeta.get("pid")
                if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
                    continue
                if _is_pid_alive(pid):
                    continue

                if nmeta.get("worker_pid") and nmeta.get("pid") and _is_pid_alive(nmeta["pid"]):
                    continue
                nid = ndir.name
                did_reap = False
                with _file_lock(sdir / ".lock"):
                    if not mfile.exists():
                        continue
                    try:
                        fresh = _read_json(mfile)
                    except Exception:
                        continue
                    if (fresh.get("status") in ("running", "queued")
                            and (fresh.get("worker_pid") or fresh.get("pid")) == pid
                            and fresh.get("run_id") == nmeta.get("run_id")):
                        now = utc_now_iso()
                        fresh["status"] = "failed"
                        fresh["pid"] = fresh["worker_pid"] = None
                        fresh["reason"] = "执行进程已中断，请检查产物后手动重跑"
                        fresh["verification"] = "skipped"
                        fresh["ended_at"] = now
                        fresh["updated_at"] = now
                        _atomic_write_json(mfile, fresh)
                        _touch_session_and_canvas(sid, cid, now)
                        did_reap = True

                if did_reap:
                    task_events.signal(cdir)
                    reaped += 1
                    with contextlib.suppress(Exception):
                        append_log(
                            sid,
                            cid,
                            nid,
                            f"[cli-mesh] 检测到进程 (pid={pid}) 已异常退出，已自动回收运行态",
                        )

    if reaped > 0:
        notify_change("reap")
    return reaped


def find_running_artifact_conflicts(
    artifacts: List[str], cwd: str = ""
) -> List[Dict[str, Any]]:
    """Find running nodes (across all sessions/canvases) declaring overlapping artifact paths."""
    reap_stale_running_nodes()
    target_paths = {
        norm
        for item in (artifacts or [])
        if (norm := _normalize_artifact_path(item, cwd=cwd))
    }
    if not target_paths:
        return []

    root = _sessions_root()
    if not root.exists():
        return []

    conflicts: List[Dict[str, Any]] = []
    for sdir in root.iterdir():
        if not sdir.is_dir():
            continue
        canvases_dir = sdir / "canvases"
        if not canvases_dir.exists():
            continue
        for cdir in canvases_dir.iterdir():
            if not cdir.is_dir():
                continue
            nodes_dir = cdir / "nodes"
            if not nodes_dir.exists():
                continue
            for ndir in nodes_dir.iterdir():
                mfile = ndir / "meta.json"
                if not ndir.is_dir() or not mfile.exists():
                    continue
                try:
                    nmeta = _read_json(mfile)
                except Exception:
                    continue
                if nmeta.get("status") != "running":
                    continue
                if nmeta.get("workspace_mode", "shared") != "shared":
                    continue
                node_artifacts = nmeta.get("artifacts") or []
                if not node_artifacts:
                    continue
                node_cwd = str(nmeta.get("cwd") or "")
                seen_in_node = set()
                for raw_art in node_artifacts:
                    norm_art = _normalize_artifact_path(raw_art, cwd=node_cwd)
                    if not norm_art or norm_art in seen_in_node:
                        continue
                    seen_in_node.add(norm_art)
                    if norm_art in target_paths:
                        conflicts.append(
                            {
                                "file": norm_art,
                                "session_id": str(nmeta.get("session_id") or sdir.name),
                                "canvas_id": str(nmeta.get("canvas_id") or cdir.name),
                                "node_id": str(nmeta.get("node_id") or ndir.name),
                                "cli": str(nmeta.get("cli") or ""),
                                "label": str(nmeta.get("label") or ""),
                            }
                        )
    return conflicts


def read_logs(
    session_id: str,
    canvas_id: str,
    node_id: str,
    tail: Optional[int] = None,
) -> Dict[str, Any]:
    sid = _safe_id(session_id)
    cid = _safe_id(canvas_id)
    nid = _safe_id(node_id)
    effective_sid = resolve_effective_session_id(sid, cid)
    ndir = _node_dir(effective_sid, cid, nid)
    meta_path = ndir / "meta.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"Node not found: {sid}/{cid}/{nid}")
    meta = _read_json(meta_path)
    log_path = ndir / "output.log"
    if log_path.exists():
        raw = log_path.read_text(encoding="utf-8", errors="replace")
        size = log_path.stat().st_size
    else:
        raw = ""
        size = 0

    lines = raw.splitlines()
    if tail is not None and tail >= 0:
        lines = lines[-tail:] if tail > 0 else []
        out_text = ("\n".join(lines) + "\n") if lines else ""
    else:
        out_text = raw

    return {
        "session_id": sid,
        "canvas_id": cid,
        "node_id": nid,
        "log": out_text,
        "lines": lines,
        "log_truncated": bool(meta.get("log_truncated", False)),
        "log_pruned": bool(meta.get("log_pruned", False)),
        "log_bytes": size,
    }


def _read_tail_lines(log_path: Path, count: int = 5) -> List[str]:
    if not log_path.exists() or count <= 0:
        return []
    try:
        size = log_path.stat().st_size
        if size == 0:
            return []
        # Read at most last 16KB for fast tail extraction
        read_size = min(size, 16384)
        with open(log_path, "rb") as fp:
            fp.seek(size - read_size)
            chunk = fp.read(read_size).decode("utf-8", errors="replace")
        lines = chunk.splitlines()
        return lines[-count:]
    except OSError:
        return []


def list_sessions(
    initiator: Optional[str] = None, sort_by: str = "smart"
) -> List[Dict[str, Any]]:
    root = _sessions_root()
    if not root.exists():
        return []

    existing_agy_prefixes = set()
    for entry in root.iterdir():
        if (
            entry.is_dir()
            and entry.name.startswith("agy_")
            and len(entry.name) == 16
            and (entry / "session.json").exists()
        ):
            existing_agy_prefixes.add(entry.name[4:].lower())

    from . import issues, checks
    results: List[Dict[str, Any]] = []
    for entry in root.iterdir():
        if not entry.is_dir():
            continue
        if (
            _UUID_RE.match(entry.name)
            and entry.name[:12].lower() in existing_agy_prefixes
        ):
            continue
        sfile = entry / "session.json"
        if not sfile.exists():
            continue
        try:
            sdata = _read_json(sfile)
        except Exception:
            continue
        if initiator and normalize_initiator(str(sdata.get("initiator") or "")) != normalize_initiator(initiator):
            continue

        dirs_to_scan = [entry] + _find_raw_uuid_alias_dirs(entry.name)
        canvases = []
        total_nodes = 0
        done_nodes = 0
        failed_nodes = 0
        blocked_nodes = 0
        review_nodes = 0
        running_nodes = 0
        queued_nodes = 0
        latest_updated_at = str(sdata.get("updated_at") or "")
        latest_updated_dt = parse_iso(latest_updated_at)

        for scan_dir in dirs_to_scan:
            if scan_dir != entry:
                alias_sfile = scan_dir / "session.json"
                if alias_sfile.exists():
                    try:
                        alias_sdata = _read_json(alias_sfile)
                        alias_ts = str(alias_sdata.get("updated_at") or "")
                        alias_dt = parse_iso(alias_ts)
                        if alias_dt > latest_updated_dt:
                            latest_updated_dt = alias_dt
                            latest_updated_at = alias_ts
                    except Exception:
                        pass

            canvases_dir = scan_dir / "canvases"
            if canvases_dir.exists():
                for cdir in canvases_dir.iterdir():
                    cfile = cdir / "canvas.json"
                    if not cdir.is_dir() or not cfile.exists():
                        continue
                    try:
                        cdata = _read_json(cfile)
                    except (OSError, ValueError):
                        continue
                    cdata["canvas_id"] = cdir.name
                    cdata["nodes"] = []
                    canvases.append(cdata)
                    cts = str(cdata.get("updated_at") or cdata.get("created_at") or "")
                    cdt = parse_iso(cts)
                    if scan_dir != entry and cdt > latest_updated_dt:
                        latest_updated_dt = cdt
                        latest_updated_at = cts
                    nodes_dir = cdir / "nodes"
                    if nodes_dir.exists():
                        for ndir in nodes_dir.iterdir():
                            mfile = ndir / "meta.json"
                            if not ndir.is_dir() or not mfile.exists():
                                continue
                            try:
                                nmeta = _read_json(mfile)
                            except Exception:
                                continue
                            cdata["nodes"].append({"status": nmeta.get("status", "queued"),
                                                   "resolution": nmeta.get("resolution"),
                                                   "verification_issue": bool(checks.verification_issue(nmeta)),
                                                   "partial_check": bool(nmeta.get("partial_check"))})
                            total_nodes += 1
                            st = nmeta.get("status", "queued")
                            if st == "done":
                                done_nodes += 1
                            elif st == "review":
                                review_nodes += 1
                            elif st == "blocked":
                                blocked_nodes += 1
                            elif st == "failed":
                                failed_nodes += 1
                            elif st == "running":
                                running_nodes += 1
                            elif st == "queued":
                                queued_nodes += 1

        item = dict(sdata)
        item["updated_at"] = latest_updated_at
        item["pinned"] = bool(sdata.get("pinned", False))
        item["canvas_count"] = len(canvases)
        item["total_nodes"] = total_nodes
        item["done_nodes"] = done_nodes
        item["failed_nodes"] = failed_nodes
        item["running_nodes"] = running_nodes
        item["queued_nodes"] = queued_nodes
        item["blocked_nodes"] = blocked_nodes
        item["review_nodes"] = review_nodes
        item.update(issues.summarize(canvases))
        results.append(item)

    sort_mode = (sort_by or "smart").strip().lower()
    if sort_mode == "recent":
        results.sort(key=lambda x: x.get("updated_at") or "", reverse=True)
    else:
        results.sort(
            key=lambda x: (
                bool(x.get("pinned", False)),
                x.get("status") == "running",
                x.get("updated_at") or "",
            ),
            reverse=True,
        )
    return results


def get_session_detail(session_id: str, *, include_logs: bool = True,
                       canvas_id: Optional[str] = None) -> Dict[str, Any]:
    sid = _safe_id(session_id)
    sdir = _session_dir(sid)
    sfile = sdir / "session.json"
    if not sfile.exists():
        raise FileNotFoundError(f"Session not found: {sid}")

    sdata = _read_json(sfile)
    sdata["pinned"] = bool(sdata.get("pinned", False))
    latest_updated_at = str(sdata.get("updated_at") or "")
    latest_updated_dt = parse_iso(latest_updated_at)

    canvases: List[Dict[str, Any]] = []
    dirs_to_load = [sdir] + _find_raw_uuid_alias_dirs(sid)
    for load_dir in dirs_to_load:
        if load_dir != sdir:
            alias_sfile = load_dir / "session.json"
            if alias_sfile.exists():
                try:
                    alias_sdata = _read_json(alias_sfile)
                    alias_ts = str(alias_sdata.get("updated_at") or "")
                    alias_dt = parse_iso(alias_ts)
                    if alias_dt > latest_updated_dt:
                        latest_updated_dt = alias_dt
                        latest_updated_at = alias_ts
                except Exception:
                    pass
        canvases_dir = load_dir / "canvases"
        if not canvases_dir.exists():
            continue
        for cdir in canvases_dir.iterdir():
            if canvas_id and cdir.name != canvas_id:
                continue
            cfile = cdir / "canvas.json"
            if not cdir.is_dir() or not cfile.exists():
                continue
            try:
                cdata = _read_json(cfile)
            except Exception:
                continue
            cdata["session_id"] = sid
            nodes: List[Dict[str, Any]] = []
            nodes_dir = cdir / "nodes"
            if nodes_dir.exists():
                for ndir in nodes_dir.iterdir():
                    mfile = ndir / "meta.json"
                    if not ndir.is_dir() or not mfile.exists():
                        continue
                    try:
                        nmeta = _read_json(mfile)
                    except Exception:
                        continue
                    nmeta["session_id"] = sid
                    if include_logs:
                        log_path = ndir / "output.log"
                        nmeta["log_bytes"] = (
                            log_path.stat().st_size if log_path.exists() else 0
                        )
                        nmeta["log_tail"] = _read_tail_lines(log_path, count=5)
                    nodes.append(nmeta)
            nodes.sort(
                key=lambda n: (int(n.get("layer", 0)), n.get("created_at") or "")
            )
            cdata["nodes"] = nodes
            canvases.append(cdata)

    sdata["updated_at"] = latest_updated_at
    from . import issues
    canvases.sort(key=issues.order, reverse=True)
    return {"session": sdata, "canvases": canvases}


def toggle_pin(session_id: str, pinned: Optional[bool] = None) -> Dict[str, Any]:
    sid = _safe_id(session_id)
    sdir = _session_dir(sid)
    sfile = sdir / "session.json"
    if not sfile.exists():
        raise FileNotFoundError(f"Session not found: {sid}")

    with _file_lock(sdir / ".lock"):
        sdata = _read_json(sfile)
        if pinned is None:
            new_val = not bool(sdata.get("pinned", False))
        else:
            new_val = bool(pinned)
        sdata["pinned"] = new_val
        sdata["updated_at"] = utc_now_iso()
        _atomic_write_json(sfile, sdata)
    notify_change("session_pinned")
    return sdata


def _dir_size(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for root, _, files in os.walk(path):
        for fname in files:
            fpath = Path(root) / fname
            with contextlib.suppress(OSError):
                total += fpath.stat().st_size
    return total


def gc(
    days: int = 30,
    max_canvases: int = 200,
    mode: str = "prune_logs",
) -> Dict[str, Any]:
    # Prevent cleanup racing the archival/reset step of a manual rerun.
    with _file_lock(get_home() / ".schedule.lock"):
        return _collect(days, max_canvases, mode)


def _collect(days: int, max_canvases: int, mode: str) -> Dict[str, Any]:
    if mode not in ("prune_logs", "delete_all"):
        raise ValueError(f"Invalid gc mode: {mode!r}")

    root = _sessions_root()
    now = dt.datetime.now(dt.timezone.utc)
    cutoff = now - dt.timedelta(days=days)

    scanned_canvases = 0
    skipped_pinned = 0
    skipped_running = 0
    affected_canvases = 0
    affected_nodes = 0
    deleted_sessions = 0
    freed_bytes = 0

    # Collect candidate canvases: (updated_dt, session_id, canvas_id, cdir)
    candidates: List[Tuple[dt.datetime, str, str, Path]] = []
    if root.exists():
        for sdir in root.iterdir():
            if not sdir.is_dir():
                continue
            sfile = sdir / "session.json"
            if not sfile.exists():
                continue
            try:
                sdata = _read_json(sfile)
            except Exception:
                continue
            sid = sdata.get("session_id", sdir.name)
            is_pinned = bool(sdata.get("pinned", False))
            canvases_dir = sdir / "canvases"
            if not canvases_dir.exists():
                continue
            for cdir in canvases_dir.iterdir():
                cfile = cdir / "canvas.json"
                if not cdir.is_dir() or not cfile.exists():
                    continue
                scanned_canvases += 1
                if is_pinned:
                    skipped_pinned += 1
                    continue
                # Check if any node is running
                has_running = False
                nodes_dir = cdir / "nodes"
                if nodes_dir.exists():
                    for ndir in nodes_dir.iterdir():
                        mfile = ndir / "meta.json"
                        if ndir.is_dir() and mfile.exists():
                            try:
                                if _read_json(mfile).get("status") in ("queued", "running", "review"):
                                    has_running = True
                                    break
                            except Exception:
                                pass
                if has_running:
                    skipped_running += 1
                    continue
                try:
                    cdata = _read_json(cfile)
                except Exception:
                    continue
                cid = cdata.get("canvas_id", cdir.name)
                updated_dt = parse_iso(
                    cdata.get("updated_at") or cdata.get("created_at")
                )
                candidates.append((updated_dt, sid, cid, cdir))

    # Sort newest first; canvases older than cutoff OR beyond max_canvases are expired
    candidates.sort(key=lambda item: item[0], reverse=True)
    expired: List[Tuple[dt.datetime, str, str, Path]] = []
    for idx, item in enumerate(candidates):
        updated_dt = item[0]
        if idx >= max_canvases or updated_dt < cutoff:
            expired.append(item)

    touched_sessions = set()
    for _, sid, cid, cdir in expired:
        sdir = _session_dir(sid)
        with _file_lock(sdir / ".lock"):
            if not cdir.exists():
                continue
            # A queued task may have been submitted since the first scan.
            if any(_read_json(p).get("status") in ("running", "queued", "review")
                   for p in (cdir / "nodes").glob("*/meta.json")):
                skipped_running += 1
                continue
            if mode == "prune_logs":
                nodes_dir = cdir / "nodes"
                canvas_had_change = False
                if nodes_dir.exists():
                    for ndir in nodes_dir.iterdir():
                        mfile = ndir / "meta.json"
                        if not ndir.is_dir() or not mfile.exists():
                            continue
                        log_path = ndir / "output.log"
                        size = log_path.stat().st_size if log_path.exists() else 0
                        meta = _read_json(mfile)
                        for snapshot in (ndir / "runs").glob("*/meta.json"):
                            log = snapshot.with_name("output.log")
                            old = _read_json(snapshot)
                            if log.exists() and (log.stat().st_size or not old.get("log_pruned")):
                                freed_bytes += log.stat().st_size
                                log.write_text("", encoding="utf-8")
                                old.update(log_pruned=True, log_bytes=0)
                                _atomic_write_json(snapshot, old)
                                canvas_had_change = True
                        if size > 0 or not meta.get("log_pruned", False):
                            if log_path.exists():
                                log_path.write_text("", encoding="utf-8")
                            freed_bytes += size
                            meta["log_pruned"] = True
                            meta["log_bytes"] = 0
                            meta["updated_at"] = utc_now_iso()
                            _atomic_write_json(mfile, meta)
                            affected_nodes += 1
                            canvas_had_change = True
                if canvas_had_change:
                    affected_canvases += 1
            else:  # delete_all
                nodes_dir = cdir / "nodes"
                if nodes_dir.exists():
                    affected_nodes += sum(
                        1
                        for ndir in nodes_dir.iterdir()
                        if ndir.is_dir() and (ndir / "meta.json").exists()
                    )
                freed_bytes += _dir_size(cdir)
                shutil.rmtree(cdir, ignore_errors=True)
                affected_canvases += 1
                touched_sessions.add(sid)

    if mode == "delete_all":
        for sid in touched_sessions:
            sdir = _session_dir(sid)
            if not sdir.exists():
                continue
            canvases_dir = sdir / "canvases"
            remaining = 0
            if canvases_dir.exists():
                remaining = sum(
                    1
                    for cdir in canvases_dir.iterdir()
                    if cdir.is_dir() and (cdir / "canvas.json").exists()
                )
            if remaining == 0:
                freed_bytes += _dir_size(sdir)
                shutil.rmtree(sdir, ignore_errors=True)
                deleted_sessions += 1

    if affected_canvases > 0 or deleted_sessions > 0:
        notify_change("gc")

    return {
        "ok": True,
        "mode": mode,
        "days": days,
        "max_canvases": max_canvases,
        "scanned_canvases": scanned_canvases,
        "affected_canvases": affected_canvases,
        "affected_nodes": affected_nodes,
        "deleted_sessions": deleted_sessions,
        "freed_bytes": freed_bytes,
        "skipped_pinned": skipped_pinned,
        "skipped_running": skipped_running,
    }


def get_fs_fingerprint(home: Optional[Path] = None) -> Tuple[int, int, int]:
    """Return a lightweight (file_count, max_mtime_ns, total_size) tuple for SSE polling."""
    root = _sessions_root(home)
    if not root.exists():
        return (0, 0, 0)
    count = 0
    max_mtime = 0
    total_size = 0
    for dirpath, subdirs, filenames in os.walk(root):
        # Historical logs are immutable. The parent node changes on each retry.
        if "meta.json" in filenames:
            subdirs[:] = [d for d in subdirs if d not in ("runs", "deliveries")]
        for fname in filenames:
            if fname.startswith(".tmp_") or fname.endswith(".lock"):
                continue
            fpath = os.path.join(dirpath, fname)
            try:
                st = os.stat(fpath)
                count += 1
                if st.st_mtime_ns > max_mtime:
                    max_mtime = st.st_mtime_ns
                total_size += st.st_size
            except OSError:
                continue
    return (count, max_mtime, total_size)

"""CLI Mesh per-node run history."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import store


def _validate_id(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"Invalid {name}: {value!r}")
    try:
        return store._safe_id(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid {name}: {value!r}") from exc


def _validate_run_id(run_id: Any) -> str:
    value = _validate_id(run_id, "run_id")
    if value == "current":
        raise ValueError("Invalid run_id: 'current' is reserved")
    return value


def _resolve_node(session_id: str, canvas_id: str, node_id: str) -> Tuple[str, Path]:
    sid = _validate_id(session_id, "session_id")
    cid = _validate_id(canvas_id, "canvas_id")
    nid = _validate_id(node_id, "node_id")
    effective_sid = store.resolve_effective_session_id(sid, cid)
    ndir = store._node_dir(effective_sid, cid, nid)
    if not (ndir / "meta.json").exists():
        raise FileNotFoundError(f"Node not found: {sid}/{cid}/{nid}")
    return sid, ndir


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=".tmp_run_", suffix=".log", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "wb") as fp:
            fp.write(data)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tmp_name, path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def _attempt(meta: Dict[str, Any]) -> int:
    try:
        return max(1, int(meta.get("attempt", 1)))
    except (TypeError, ValueError):
        return 1


def _snapshot(meta: Dict[str, Any], run_id: str, current: bool) -> Dict[str, Any]:
    item = dict(meta)
    item["run_id"] = str(item.get("run_id") or run_id)
    item["attempt"] = _attempt(item)
    item.setdefault("reason", None)
    item["current"] = current
    return item


def archive(session_id: str, canvas_id: str, node_id: str, *, result=None) -> Dict[str, Any]:
    """Copy the current run into runs/; the caller holds the scheduling lock."""
    _, ndir = _resolve_node(session_id, canvas_id, node_id)
    meta = dict(store._read_json(ndir / "meta.json"))
    runs_dir = ndir / "runs"

    if result is not None:
        meta.update(result)
        meta["updated_at"] = result["ended_at"]
    raw_run_id = meta.get("run_id")
    if raw_run_id is None or raw_run_id == "":
        run_id = store._gen_id("run")
        while (runs_dir / run_id).exists():
            run_id = store._gen_id("run")
        meta["run_id"] = run_id
        meta["attempt"] = 1
    else:
        run_id = _validate_run_id(raw_run_id)
        meta["attempt"] = _attempt(meta)

    run_dir = runs_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    log_path = ndir / "output.log"
    log_data = log_path.read_bytes() if log_path.exists() else b""
    meta["log_bytes"] = len(log_data)
    _atomic_write_bytes(run_dir / "output.log", log_data)
    store._atomic_write_json(run_dir / "meta.json", meta)
    return meta


def list_runs(session_id: str, canvas_id: str, node_id: str) -> List[Dict[str, Any]]:
    with store._file_lock(store.get_home() / ".schedule.lock"):
        return _list_runs(session_id, canvas_id, node_id)


def _list_runs(session_id: str, canvas_id: str, node_id: str) -> List[Dict[str, Any]]:
    _, ndir = _resolve_node(session_id, canvas_id, node_id)
    current = store._read_json(ndir / "meta.json")
    result = [_snapshot(current, "current", True)]
    archived: List[Dict[str, Any]] = []
    runs_dir = ndir / "runs"
    if runs_dir.exists():
        for run_dir in runs_dir.iterdir():
            if not run_dir.is_dir() or not (run_dir / "meta.json").exists():
                continue
            try:
                run_id = _validate_run_id(run_dir.name)
                meta = store._read_json(run_dir / "meta.json")
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            archived.append(_snapshot(meta, run_id, False))
    archived.sort(
        key=lambda item: (
            _attempt(item),
            str(item.get("started_at") or item.get("created_at") or ""),
            str(item.get("run_id") or ""),
        ),
        reverse=True,
    )
    result.extend(archived)
    return result


def _read_archived_logs(
    sid: str, cid: str, nid: str, run_dir: Path, tail: Optional[int]
) -> Dict[str, Any]:
    meta = store._read_json(run_dir / "meta.json")
    log_path = run_dir / "output.log"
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


def activity_meta(logs: Dict[str, Any], run_id: str) -> Dict[str, Any]:
    """Use metadata for exactly the displayed attempt, including after a handoff."""
    _validate_run_id(run_id)
    _, folder = _resolve_node(logs["session_id"], logs["canvas_id"], logs["node_id"])
    meta = store._read_json(folder / "meta.json")
    if meta.get("run_id") != run_id:
        meta = store._read_json(folder / "runs" / run_id / "meta.json")
    if meta.get("run_id") != run_id or meta.get("log_pruned"):
        return {}
    return meta


def read_logs(session_id: str, canvas_id: str, node_id: str,
              run_id: Optional[str], tail: Optional[int] = None) -> Dict[str, Any]:
    if tail is not None and (type(tail) is not int or tail < 0):
        raise ValueError("tail 必须是非负整数")
    with store._file_lock(store.get_home() / ".schedule.lock"):
        return _read_logs(session_id, canvas_id, node_id, run_id, tail)


def _read_logs(
    session_id: str,
    canvas_id: str,
    node_id: str,
    run_id: Optional[str],
    tail: Optional[int] = None,
) -> Dict[str, Any]:
    sid, ndir = _resolve_node(session_id, canvas_id, node_id)
    if run_id is None or run_id == "" or run_id == "current":
        return store.read_logs(sid, canvas_id, node_id, tail=tail)
    validated_run_id = _validate_run_id(run_id)

    current = store._read_json(ndir / "meta.json")
    if current.get("run_id") == validated_run_id:
        return store.read_logs(sid, canvas_id, node_id, tail=tail)

    run_dir = ndir / "runs" / validated_run_id
    if not (run_dir / "meta.json").exists():
        raise FileNotFoundError(
            f"Run not found: {sid}/{canvas_id}/{node_id}/{validated_run_id}"
        )
    return _read_archived_logs(sid, canvas_id, node_id, run_dir, tail)

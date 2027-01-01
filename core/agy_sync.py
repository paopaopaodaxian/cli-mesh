"""Antigravity built-in subagents & MCP CLI auto-synchronizer for CLI Mesh.

Pure Python 3 standard library. Scans `~/.gemini/antigravity/brain` (or
`CLI_MESH_AGY_BRAIN`) and incrementally mirrors top-level conversations into CLI Mesh's
file-backed store without clobbering user `pinned` state.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from . import context_samples, native_usage, store

CONV_ID_RE = re.compile(r'\\?"conversationId\\?"\s*:\s*\\?"([a-fA-F0-9-]+)\\?"')
USER_REQUEST_RE = re.compile(r"<USER_REQUEST>(.*?)</USER_REQUEST>", re.DOTALL)
XML_BLOCK_RE = re.compile(
    r"<(ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|EPHEMERAL_MESSAGE|SYSTEM_MESSAGE)[^>]*>.*?</\1>",
    re.DOTALL,
)
XML_TAG_RE = re.compile(r"<[^>]+>")
SENDER_RE = re.compile(r"sender=([a-fA-F0-9-]+)")
CONTENT_FIELD_RE = re.compile(r"content=(.*)", re.DOTALL)

RUNNING_RECENT_WINDOW_SEC = 120.0

_CACHE_LOCK = threading.Lock()
# Maps (home_str, brain_str, conv_id) -> (mtime_ns, db_title) for settled conversations
_MTIME_CACHE: Dict[Tuple[str, str, str], Tuple[int, str]] = {}


def reset_cache() -> None:
    """Clear the in-memory incremental mtime cache (mainly for tests)."""
    with _CACHE_LOCK:
        _MTIME_CACHE.clear()


def get_brain_dir() -> Path:
    env_dir = os.environ.get("CLI_MESH_AGY_BRAIN", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return (Path.home() / ".gemini" / "antigravity" / "brain").resolve()


def get_agy_db_path(brain_dir: Optional[Path] = None) -> Path:
    env_db = os.environ.get("CLI_MESH_AGY_DB", "").strip()
    if env_db:
        return Path(env_db).expanduser().resolve()
    bdir = Path(brain_dir).expanduser().resolve() if brain_dir else get_brain_dir()
    return bdir.parent / "conversation_summaries.db"


def _load_agy_titles(brain_dir: Path) -> Dict[str, str]:
    """Read-only lookup of conversation titles from Antigravity's SQLite DB."""
    db_path = get_agy_db_path(brain_dir)
    if not db_path.is_file():
        return {}
    titles: Dict[str, str] = {}
    conn: Optional[sqlite3.Connection] = None
    try:
        uri = f"{db_path.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=1.0)
        cur = conn.execute("SELECT conversation_id, title FROM conversation_summaries")
        for row in cur.fetchall():
            if not row or len(row) < 2:
                continue
            cid = str(row[0] or "").strip()
            title = str(row[1] or "").strip()
            if cid and title:
                titles[cid] = title
    except Exception:
        return {}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return titles


def _decode_arg(value: Any) -> Any:
    """Safely unwrap JSON-encoded string values from transcript tool_calls args."""
    if not isinstance(value, str):
        return value
    raw = value.strip()
    if not raw:
        return ""
    try:
        decoded = json.loads(raw)
        return decoded
    except Exception:
        return value


def _decode_str_arg(value: Any) -> str:
    decoded = _decode_arg(value)
    if decoded is None:
        return ""
    if isinstance(decoded, str):
        return decoded
    return json.dumps(decoded, ensure_ascii=False)


def _extract_user_text(raw_content: str) -> str:
    if not raw_content:
        return ""
    m = USER_REQUEST_RE.search(raw_content)
    if m:
        text = m.group(1)
    else:
        text = XML_BLOCK_RE.sub("", raw_content)
        text = XML_TAG_RE.sub("", text)
    return text.strip()


def _compact_summary(text: str, max_len: int) -> str:
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[:max_len]


def _extract_system_message_body(raw_content: str) -> str:
    if not raw_content:
        return ""
    m = CONTENT_FIELD_RE.search(raw_content)
    body = m.group(1) if m else raw_content
    body = body.replace("</SYSTEM_MESSAGE>", "").strip()
    return body


def _compute_duration_sec(started_at: Optional[str], ended_at: Optional[str]) -> Optional[float]:
    if not started_at or not ended_at:
        return None
    s_dt = store.parse_iso(started_at)
    e_dt = store.parse_iso(ended_at)
    if s_dt.timestamp() <= 0 or e_dt.timestamp() <= 0:
        return None
    diff = (e_dt - s_dt).total_seconds()
    return round(max(0.0, diff), 3)


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fp:
            for line in fp:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        records.append(obj)
                except Exception:
                    continue
    except OSError:
        return []
    return records


def _collect_subagent_ids_from_file(path: Path) -> Set[str]:
    found: Set[str] = set()
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return found
    if "invoke_subagent" not in text:
        return found
    for m in CONV_ID_RE.finditer(text):
        found.add(m.group(1))
    return found


def _inspect_subagent_transcript(
    brain_dir: Path, sub_id: str, now_ts: Optional[float] = None
) -> Tuple[str, Optional[str], str]:
    """Inspect a subagent's own transcript when parent hasn't received SYSTEM_MESSAGE.

    Returns (status, ended_at_iso, fallback_output_text).
    """
    tpath = brain_dir / sub_id / ".system_generated" / "logs" / "transcript.jsonl"
    if not tpath.exists():
        return "running", None, ""
    try:
        st = tpath.stat()
    except OSError:
        return "running", None, ""

    now = time.time() if now_ts is None else now_ts
    if (now - st.st_mtime) <= RUNNING_RECENT_WINDOW_SEC:
        return "running", None, ""

    records = _read_jsonl(tpath)
    last_planner: Optional[Dict[str, Any]] = None
    for rec in records:
        if rec.get("type") == "PLANNER_RESPONSE":
            last_planner = rec

    if last_planner is not None:
        content = str(last_planner.get("content") or "").strip()
        # An inactive planner transcript is not a reply to the parent.
        return "unknown", None, content

    return "running", None, ""


def _match_generic_responses(
    records: List[Dict[str, Any]], planner_idx: int, tool_calls: List[Dict[str, Any]]
) -> Dict[int, Dict[str, Any]]:
    """Map each tool_call index in a PLANNER_RESPONSE to its subsequent GENERIC record."""
    generics: List[Dict[str, Any]] = []
    j = planner_idx + 1
    while j < len(records):
        rec = records[j]
        if rec.get("type") == "GENERIC":
            generics.append(rec)
            j += 1
        else:
            break

    mapping: Dict[int, Dict[str, Any]] = {}
    if not generics:
        return mapping

    # Fast path: 1-to-1 positional alignment when counts match or enough generics exist
    used_indices: Set[int] = set()
    for tc_idx, tc in enumerate(tool_calls):
        if tc.get("name") == "invoke_subagent":
            # Prefer positional match if it contains conversationId
            if tc_idx < len(generics) and CONV_ID_RE.search(str(generics[tc_idx].get("content") or "")):
                mapping[tc_idx] = generics[tc_idx]
                used_indices.add(tc_idx)
            else:
                # Fallback: first unused GENERIC with conversationId
                for g_idx, g in enumerate(generics):
                    if g_idx in used_indices:
                        continue
                    if CONV_ID_RE.search(str(g.get("content") or "")):
                        mapping[tc_idx] = g
                        used_indices.add(g_idx)
                        break

    for tc_idx, tc in enumerate(tool_calls):
        if tc_idx in mapping:
            continue
        if tc_idx < len(generics) and tc_idx not in used_indices:
            mapping[tc_idx] = generics[tc_idx]
            used_indices.add(tc_idx)
        else:
            for g_idx, g in enumerate(generics):
                if g_idx not in used_indices:
                    mapping[tc_idx] = g
                    used_indices.add(g_idx)
                    break

    return mapping


def parse_conversation(
    conv_id: str,
    transcript_path: Path,
    brain_dir: Path,
    now_ts: Optional[float] = None,
    db_title: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Parse one top-level Antigravity transcript into structured session/canvas/node data.

    Only collaboration turns create canvases. Standalone chats keep session totals.
    """
    records = _read_jsonl(transcript_path)
    if not records:
        return None

    # Pre-index SYSTEM_MESSAGE replies by sender=<sub_id>
    replies_by_sender: Dict[str, List[Dict[str, Any]]] = {}
    for rec in records:
        if rec.get("type") != "SYSTEM_MESSAGE":
            continue
        content = str(rec.get("content") or "")
        m = SENDER_RE.search(content)
        if not m:
            continue
        sender_id = m.group(1)
        replies_by_sender.setdefault(sender_id, []).append(
            {
                "created_at": rec.get("created_at"),
                "body": _extract_system_message_body(content),
            }
        )

    turns: List[Dict[str, Any]] = []
    current_turn: Optional[Dict[str, Any]] = None
    first_user_title = ""
    has_running_node = False
    activity = {"state": "unknown"}

    for idx, rec in enumerate(records):
        rtype = rec.get("type")
        if rtype == "USER_INPUT":
            activity = dict(state="run", started_at=rec.get("created_at"))
            user_text = _extract_user_text(str(rec.get("content") or ""))
            if user_text and not first_user_title:
                first_user_title = _compact_summary(user_text, 32)
            turn_idx = len(turns) + 1
            current_turn = {
                "turn_idx": turn_idx,
                "user_text": user_text,
                "summary": _compact_summary(user_text, 28) or f"回合 {turn_idx}",
                "created_at": rec.get("created_at") or store.utc_now_iso(),
                "nodes": [],
            }
            turns.append(current_turn)
            continue

        if rtype in ("CANCELED", "CANCELLED", "TURN_ABORTED"):
            activity.update(state="stop", ended_at=rec.get("created_at"))
        if rtype != "PLANNER_RESPONSE":
            continue

        tool_calls = rec.get("tool_calls")
        # A finished tool invocation is not a final planner response.
        status = str(rec.get("status") or "DONE").upper()
        if status in ("CANCELED", "CANCELLED", "ABORTED"):
            activity.update(state="stop", ended_at=rec.get("created_at"))
        elif status in ("FAILED", "ERROR"):
            activity.update(state="error", ended_at=rec.get("created_at"))
        elif tool_calls or status in ("RUNNING", "PENDING"):
            activity.update(state="run", ended_at=None)
        elif status in ("DONE", "COMPLETED"):
            activity.update(state="done", ended_at=rec.get("created_at"))
        if not isinstance(tool_calls, list) or not tool_calls:
            continue

        if current_turn is None:
            current_turn = {
                "turn_idx": 1,
                "user_text": "",
                "summary": "回合 1",
                "created_at": rec.get("created_at") or store.utc_now_iso(),
                "nodes": [],
            }
            turns.append(current_turn)

        generic_map = _match_generic_responses(records, idx, tool_calls)
        step_idx = rec.get("step_index", idx)
        started_at = rec.get("created_at")

        for tc_idx, tc in enumerate(tool_calls):
            if not isinstance(tc, dict):
                continue
            tc_name = tc.get("name")
            args = tc.get("args") or {}
            if not isinstance(args, dict):
                args = {}

            if tc_name == "invoke_subagent":
                role = _decode_str_arg(args.get("Role")).strip()
                type_name = _decode_str_arg(args.get("TypeName")).strip() or "self"
                model = _decode_str_arg(args.get("Model")).strip() or "inherit"
                prompt = _decode_str_arg(args.get("Prompt")).strip()

                gen_rec = generic_map.get(tc_idx)
                gen_content = str(gen_rec.get("content") or "") if gen_rec else ""
                m_sub = CONV_ID_RE.search(gen_content)
                sub_id = m_sub.group(1) if m_sub else ""

                status = "running"
                ended_at: Optional[str] = None
                log_text = ""

                if sub_id and sub_id in replies_by_sender:
                    status = "done"
                    msgs = replies_by_sender[sub_id]
                    ended_at = msgs[-1].get("created_at")
                    log_text = "\n\n---\n\n".join(
                        m["body"] for m in msgs if m.get("body")
                    )
                elif sub_id:
                    status, ended_at, fallback_out = _inspect_subagent_transcript(
                        brain_dir, sub_id, now_ts=now_ts
                    )
                    if fallback_out:
                        log_text = fallback_out
                else:
                    # No subagent conversationId found in GENERIC
                    if gen_rec and str(gen_rec.get("status") or "").upper() in ("ERROR", "FAILED"):
                        status = "failed"
                        ended_at = gen_rec.get("created_at")
                        log_text = gen_content

                if status == "running":
                    has_running_node = True

                node_id = (
                    f"sub_{sub_id[:12]}"
                    if sub_id
                    else f"sub_{step_idx}_{tc_idx}"
                )
                label = role or type_name
                cmd_desc = f"invoke_subagent(type={type_name}, model={model}"
                if sub_id:
                    cmd_desc += f", id={sub_id[:8]}"
                cmd_desc += ")"

                current_turn["nodes"].append(
                    {
                        "node_id": node_id,
                        "cli": f"subagent:{type_name}",
                        "label": label,
                        "prompt": prompt,
                        "command": cmd_desc,
                        "status": status,
                        "started_at": started_at,
                        "ended_at": ended_at,
                        "duration_sec": _compute_duration_sec(started_at, ended_at),
                        "log_text": log_text,
                    }
                )

            elif tc_name == "call_mcp_tool":
                server_name = _decode_str_arg(args.get("ServerName")).strip().lower()
                if server_name not in ("codex", "claude"):
                    continue
                tool_name = _decode_str_arg(args.get("ToolName")).strip() or server_name
                raw_mcp_args = _decode_arg(args.get("Arguments"))
                if isinstance(raw_mcp_args, str):
                    try:
                        raw_mcp_args = json.loads(raw_mcp_args)
                    except Exception:
                        pass

                prompt = ""
                if isinstance(raw_mcp_args, dict):
                    for key in ("prompt", "message", "input", "task", "query"):
                        if key in raw_mcp_args and raw_mcp_args[key]:
                            prompt = str(raw_mcp_args[key])
                            break
                    if not prompt:
                        prompt = json.dumps(raw_mcp_args, ensure_ascii=False)
                elif raw_mcp_args is not None:
                    prompt = str(raw_mcp_args)

                gen_rec = generic_map.get(tc_idx)
                if gen_rec is not None:
                    gen_status = str(gen_rec.get("status") or "DONE").upper()
                    status = "failed" if gen_status in ("ERROR", "FAILED") else "done"
                    ended_at = gen_rec.get("created_at")
                    log_text = str(gen_rec.get("content") or "").strip()
                else:
                    status = "running"
                    ended_at = None
                    log_text = ""
                    has_running_node = True

                label = (
                    f"{server_name.capitalize()} MCP"
                    if tool_name.lower() == server_name
                    else f"{server_name.capitalize()} · {tool_name}"
                )
                current_turn["nodes"].append(
                    {
                        "node_id": f"mcp_{server_name}_{step_idx}_{tc_idx}",
                        "cli": server_name,
                        "label": label,
                        "prompt": prompt,
                        "command": f"call_mcp_tool({server_name}.{tool_name})",
                        "status": status,
                        "started_at": started_at,
                        "ended_at": ended_at,
                        "duration_sec": _compute_duration_sec(started_at, ended_at),
                        "log_text": log_text,
                    }
                )

    valid_turns = [t for t in turns if t["nodes"]]
    if not valid_turns and not first_user_title:
        return None

    # Deduplicate node_ids within a turn if any accidental collision occurs
    for t in valid_turns:
        seen_ids: Dict[str, int] = {}
        for n in t["nodes"]:
            base_id = n["node_id"]
            if base_id in seen_ids:
                seen_ids[base_id] += 1
                n["node_id"] = f"{base_id}_{seen_ids[base_id]}"
            else:
                seen_ids[base_id] = 0

    cleaned_db_title = (db_title or "").strip()
    title = cleaned_db_title or first_user_title or turns[0]["summary"] or f"Antigravity {conv_id[:8]}"
    created_at = records[0].get("created_at") or turns[0]["created_at"]
    updated_at = records[-1].get("created_at") or created_at
    samples = context_samples.collect("Antigravity", records)
    activity.update(thread=conv_id, updated_at=updated_at,
                    named=bool(cleaned_db_title and not any(cleaned_db_title in t["user_text"] for t in turns)),
                    context=samples[-1] if samples else None)
    # A headless AGY invocation can also have a native transcript. A marker
    # alone is not evidence: the HUD additionally requires an exact match to
    # a dispatched command from the same time. Keep the source session intact.
    if len(turns) == 1 and not valid_turns:
        text = turns[0]["user_text"].strip()
        if "$CLI_MESH_RESULT" in text or "CLI_MESH_ANSWER_BEGIN" in text:
            activity["mesh_request"] = hashlib.sha256(text.encode()).hexdigest()

    return {
        "conv_id": conv_id,
        "session_id": f"agy_{conv_id[:12]}",
        "title": title,
        "initiator": "Antigravity",
        "created_at": created_at,
        "updated_at": updated_at,
        "has_running": has_running_node,
        "turns": valid_turns,
        "controller_activity": activity,
        "controller_usage": native_usage.from_records("Antigravity", records, diagnostics=True),
    }


def _upsert_session(parsed: Dict[str, Any]) -> bool:
    """Idempotently create or update session.json while preserving `pinned`."""
    sid = parsed["session_id"]
    sdir = store._session_dir(sid)
    sfile = sdir / "session.json"
    changed = False

    with store._file_lock(sdir / ".lock"):
        if sfile.exists():
            existing = store._read_json(sfile)
            new_data = dict(existing)
            # Never overwrite user's pinned flag or custom_title
            new_data["pinned"] = bool(existing.get("pinned", False))
            if not existing.get("custom_title"):
                new_data["title"] = parsed["title"]
            new_data["controller_usage"] = parsed["controller_usage"]
            new_data["controller_activity"] = parsed["controller_activity"]
            new_data["initiator"] = "Antigravity"
            if parsed.get("updated_at") and parsed["updated_at"] > (existing.get("updated_at") or ""):
                new_data["updated_at"] = parsed["updated_at"]
            if new_data != existing:
                store._atomic_write_json(sfile, new_data)
                changed = True
        else:
            (sdir / "canvases").mkdir(parents=True, exist_ok=True)
            data = {
                "session_id": sid,
                "controller_activity": parsed["controller_activity"],
                "controller_usage": parsed["controller_usage"],
                "title": parsed["title"],
                "initiator": "Antigravity",
                "pinned": False,
                "custom_title": False,
                "created_at": parsed["created_at"],
                "updated_at": parsed["updated_at"],
            }
            store._atomic_write_json(sfile, data)
            changed = True

    return changed


def _upsert_canvas(
    session_id: str,
    canvas_id: str,
    name: str,
    created_at: str,
    updated_at: str,
) -> bool:
    sdir = store._session_dir(session_id)
    cdir = store._canvas_dir(session_id, canvas_id)
    cfile = cdir / "canvas.json"
    changed = False

    with store._file_lock(sdir / ".lock"):
        if cfile.exists():
            existing = store._read_json(cfile)
            new_data = dict(existing)
            new_data["name"] = name
            if updated_at and updated_at > (existing.get("updated_at") or ""):
                new_data["updated_at"] = updated_at
            if new_data != existing:
                store._atomic_write_json(cfile, new_data)
                changed = True
        else:
            (cdir / "nodes").mkdir(parents=True, exist_ok=True)
            data = {
                "canvas_id": canvas_id,
                "session_id": session_id,
                "name": name,
                "created_at": created_at,
                "updated_at": updated_at,
            }
            store._atomic_write_json(cfile, data)
            changed = True

    return changed


def _upsert_node(
    session_id: str,
    canvas_id: str,
    node_id: str,
    *,
    parent_ids: List[str],
    layer: int,
    cli: str,
    label: str,
    prompt: str,
    command: str,
    status: str,
    created_at: str,
    started_at: Optional[str],
    ended_at: Optional[str],
    duration_sec: Optional[float],
    log_text: str,
    agent_phase: Optional[str] = None,
    agent_receipt: Optional[str] = None,
) -> bool:
    sdir = store._session_dir(session_id)
    ndir = store._node_dir(session_id, canvas_id, node_id)
    mfile = ndir / "meta.json"
    lfile = ndir / "output.log"
    changed = False

    agent = {}
    if cli.startswith("subagent:"):
        agent_phase = {"done": "returned", "failed": "failed", "unknown": "unknown"}.get(status, "running")
    if agent_phase:
        agent = {"agent_phase": agent_phase, "agent_receipt": agent_receipt or "", "exit_code": None}

    normalized_log = (log_text.rstrip("\n") + "\n") if log_text else ""

    with store._file_lock(sdir / ".lock"):
        ndir.mkdir(parents=True, exist_ok=True)

        # Update output.log only if content changed
        old_log = ""
        if lfile.exists():
            try:
                old_log = lfile.read_text(encoding="utf-8", errors="replace")
            except OSError:
                old_log = ""
        if (not lfile.exists()) or (old_log != normalized_log):
            lfile.write_text(normalized_log, encoding="utf-8")
            changed = True

        log_bytes = lfile.stat().st_size if lfile.exists() else 0
        effective_updated = ended_at or started_at or created_at or store.utc_now_iso()

        if mfile.exists():
            existing = store._read_json(mfile)
            new_meta = dict(existing)
            new_meta.update(
                {
                    "parent_ids": parent_ids,
                    "layer": layer,
                    "cli": cli,
                    "label": label,
                    "prompt": prompt,
                    "command": command,
                    "status": status,
                    "exit_code": 0 if status == "done" else (1 if status == "failed" else None),
                    "duration_sec": duration_sec,
                    "log_bytes": log_bytes,
                    "started_at": started_at,
                    "ended_at": ended_at,
                }
            )
            new_meta.update(agent)
            if any(new_meta.get(k) != existing.get(k) for k in ("status", "started_at", "ended_at", "label")):
                new_meta.pop("resolution", None)
            if new_meta != existing:
                new_meta["updated_at"] = effective_updated
                store._atomic_write_json(mfile, new_meta)
                changed = True
        else:
            meta: Dict[str, Any] = {
                "node_id": node_id,
                "session_id": session_id,
                "canvas_id": canvas_id,
                "parent_ids": parent_ids,
                "layer": layer,
                "cli": cli,
                "label": label,
                "prompt": prompt,
                "command": command,
                "cwd": "",
                "status": status,
                "exit_code": 0 if status == "done" else (1 if status == "failed" else None),
                "duration_sec": duration_sec,
                "artifacts": [],
                "log_truncated": False,
                "log_pruned": False,
                "log_bytes": log_bytes,
                "created_at": created_at or effective_updated,
                "started_at": started_at,
                "ended_at": ended_at,
                "updated_at": effective_updated,
            }
            meta.update(agent)
            store._atomic_write_json(mfile, meta)
            changed = True

    return changed


def sync_antigravity_sessions(
    limit: int = 25,
    brain_dir: Optional[Path] = None,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Scan Antigravity transcripts and incrementally sync into CLI Mesh store."""
    bdir = Path(brain_dir).expanduser().resolve() if brain_dir else get_brain_dir()
    home_str = str(store.get_home())
    bdir_str = str(bdir)

    stats: Dict[str, Any] = {
        "ok": True,
        "brain_dir": bdir_str,
        "scanned_files": 0,
        "skipped_subagents": 0,
        "skipped_unchanged": 0,
        "skipped_empty": 0,
        "synced_sessions": 0,
        "updated_sessions": 0,
        "synced_canvases": 0,
        "synced_nodes": 0,
        "changed": False,
    }

    if not bdir.exists() or not bdir.is_dir():
        return stats

    # Discover all transcript.jsonl files sorted by mtime descending
    candidates: List[Tuple[int, str, Path]] = []
    for entry in bdir.iterdir():
        if not entry.is_dir():
            continue
        tpath = entry / ".system_generated" / "logs" / "transcript.jsonl"
        if not tpath.is_file():
            continue
        try:
            st = tpath.stat()
        except OSError:
            continue
        candidates.append((st.st_mtime_ns, entry.name, tpath))

    candidates.sort(key=lambda item: item[0], reverse=True)

    # Pass 1: collect subagent conversationIds referenced by parent conversations
    scan_window = max(limit * 4, 100) if limit > 0 else len(candidates)
    subagent_ids: Set[str] = set()
    for _, _, tpath in candidates[:scan_window]:
        subagent_ids.update(_collect_subagent_ids_from_file(tpath))

    # Pass 2: select top `limit` non-subagent active conversations
    selected: List[Tuple[int, str, Path]] = []
    for mtime_ns, conv_id, tpath in candidates:
        if conv_id in subagent_ids:
            stats["skipped_subagents"] += 1
            continue
        selected.append((mtime_ns, conv_id, tpath))
        if limit > 0 and len(selected) >= limit:
            break

    stats["scanned_files"] = len(selected)
    db_titles = _load_agy_titles(bdir)
    any_changed = False

    for mtime_ns, conv_id, tpath in selected:
        db_title = db_titles.get(conv_id, "")
        cache_key = (home_str, bdir_str, conv_id)
        cache_sig = (mtime_ns, db_title)
        with _CACHE_LOCK:
            cached_sig = _MTIME_CACHE.get(cache_key)
        if cached_sig == cache_sig:
            stats["skipped_unchanged"] += 1
            continue

        parsed = parse_conversation(conv_id, tpath, bdir, now_ts=now_ts, db_title=db_title)
        if parsed is None:
            stats["skipped_empty"] += 1
            with _CACHE_LOCK:
                _MTIME_CACHE[cache_key] = cache_sig
            continue

        session_changed = _upsert_session(parsed)
        sid = parsed["session_id"]

        for canvas_seq, turn in enumerate(parsed["turns"], start=1):
            turn_idx = turn["turn_idx"]
            cid = f"turn_{turn_idx:03d}"
            cname = f"画布 #{canvas_seq} · {turn['summary']}"
            turn_updated = turn["created_at"]
            for n in turn["nodes"]:
                cand_ts = n.get("ended_at") or n.get("started_at") or ""
                if cand_ts > turn_updated:
                    turn_updated = cand_ts

            if _upsert_canvas(sid, cid, cname, turn["created_at"], turn_updated):
                session_changed = True
            stats["synced_canvases"] += 1

            # Root node (layer=0, cli="Antigravity")
            if _upsert_node(
                sid,
                cid,
                "root",
                parent_ids=[],
                layer=0,
                cli="Antigravity",
                label="Antigravity 主控",
                prompt=turn["user_text"] or turn["summary"],
                command="",
                status="done",
                created_at=turn["created_at"],
                started_at=turn["created_at"],
                ended_at=turn["created_at"],
                duration_sec=0.0,
                log_text="",
            ):
                session_changed = True
            stats["synced_nodes"] += 1

            # Dispatched child nodes (layer=1)
            for n in turn["nodes"]:
                if _upsert_node(
                    sid,
                    cid,
                    n["node_id"],
                    parent_ids=["root"],
                    layer=1,
                    cli=n["cli"],
                    label=n["label"],
                    prompt=n["prompt"],
                    command=n["command"],
                    status=n["status"],
                    created_at=n.get("started_at") or turn["created_at"],
                    started_at=n.get("started_at"),
                    ended_at=n.get("ended_at"),
                    duration_sec=n.get("duration_sec"),
                    log_text=n.get("log_text") or "",
                ):
                    session_changed = True
                stats["synced_nodes"] += 1

        stats["synced_sessions"] += 1
        if session_changed:
            stats["updated_sessions"] += 1
            any_changed = True

        # Only cache mtime when no nodes are still running, so running->done transitions
        # driven by subagent transcript updates or timeouts are always re-checked.
        with _CACHE_LOCK:
            if parsed.get("has_running"):
                _MTIME_CACHE.pop(cache_key, None)
            else:
                _MTIME_CACHE[cache_key] = cache_sig

    # Auto-heal any legacy/unnormalized raw-UUID sessions written by older MCP processes
    try:
        sessions_root = store.get_home() / "sessions"
        if sessions_root.exists():
            for entry in list(sessions_root.iterdir()):
                if not entry.is_dir():
                    continue
                raw_sid = entry.name
                if store._UUID_RE.match(raw_sid):
                    target_sid = f"agy_{raw_sid[:12]}"
                    if (sessions_root / target_sid / "session.json").exists():
                        mres = store.merge_session_into(raw_sid, target_sid)
                        if mres.get("ok"):
                            any_changed = True
    except Exception:
        pass

    # Sync official Antigravity DB titles onto any existing agy_* sessions (even MCP-only ones without subagents)
    try:
        if db_titles:
            prefix_titles = {cid[:12]: title for cid, title in db_titles.items() if title}
            sessions_root = store.get_home() / "sessions"
            if sessions_root.exists():
                for entry in list(sessions_root.iterdir()):
                    if not entry.is_dir() or not entry.name.startswith("agy_"):
                        continue
                    prefix = entry.name[4:16]
                    db_title = prefix_titles.get(prefix)
                    if not db_title:
                        continue
                    sfile = entry / "session.json"
                    if not sfile.exists():
                        continue
                    sdata = store._read_json(sfile)
                    if not sdata or sdata.get("custom_title"):
                        continue
                    if sdata.get("title") != db_title:
                        sdata["title"] = db_title
                        store._atomic_write_json(sfile, sdata)
                        any_changed = True
    except Exception:
        pass

    if any_changed:
        stats["changed"] = True
        store.notify_change("agy_sync")

    return stats

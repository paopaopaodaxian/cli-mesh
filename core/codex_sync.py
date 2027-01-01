"""Codex local session rollout auto-synchronizer for CLI Mesh.

Pure Python 3 standard library. Scans `~/.codex/sessions/**/*.jsonl` (or
`CLI_MESH_CODEX_SESSIONS`) and incrementally mirrors top-level Codex sessions into CLI Mesh's
file-backed store without clobbering user `pinned` or `custom_title` state.
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import agy_sync, codex_titles, context_samples, native_usage, store
from .codex_titles import get_codex_db_path, get_codex_sessions_dir

XML_BLOCK_RE = re.compile(
    r"<(INSTRUCTIONS|environment_context|turn_aborted|user_action|subagent_notification|system-reminder)[^>]*>.*?</\1>",
    re.DOTALL | re.IGNORECASE,
)
XML_TAG_RE = re.compile(r"<[^>]+>")

_CACHE_LOCK = threading.Lock()
# Maps (home_str, sessions_dir_str, file_str) -> (mtime_ns, raw_id, db_title) for settled rollouts
_MTIME_CACHE: Dict[Tuple[str, str, str], Tuple[int, str, str]] = {}


def reset_cache() -> None:
    """Clear the in-memory incremental mtime cache (mainly for tests)."""
    with _CACHE_LOCK:
        _MTIME_CACHE.clear()


def _clean_user_text(raw: str) -> str:
    if not raw:
        return ""
    stripped = raw.strip()
    if stripped.startswith("# AGENTS.md instructions"):
        return ""
    cleaned = XML_BLOCK_RE.sub("", stripped)
    cleaned = XML_TAG_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _extract_message_text(content: Any) -> str:
    if isinstance(content, str):
        return _clean_user_text(content)
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, dict):
                txt = item.get("text") or item.get("input_text") or ""
                if isinstance(txt, str):
                    cleaned = _clean_user_text(txt)
                    if cleaned:
                        parts.append(cleaned)
            elif isinstance(item, str):
                cleaned = _clean_user_text(item)
                if cleaned:
                    parts.append(cleaned)
        return " ".join(parts).strip()
    return ""


def _compact_summary(text: str, max_len: int) -> str:
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[:max_len]


def _classify_function_call(name: str, args: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    """Return (cli_key, label) if `name` is a cross-agent/subagent call, else None."""
    raw = (name or "").strip()
    if not raw:
        return None
    lname = raw.lower()

    # Skip CLI Mesh's own MCP tools (already recorded directly into the same session)
    if "cli_mesh" in lname or "cli-mesh" in lname:
        return None

    if lname == "spawn_agent" or lname.endswith("__spawn_agent"):
        task_name = str(
            args.get("task_name")
            or args.get("agent_nickname")
            or args.get("role")
            or args.get("agent_type")
            or ""
        ).strip()
        label = f"Codex 子代理 · {task_name}" if task_name else "Codex 子代理"
        return "codex", label

    # MCP or direct cross-agent calls
    tool_short = raw.split("__")[-1] if "__" in raw else raw

    if "mcp__agy" in lname or "antigravity" in lname:
        label = "Antigravity MCP" if tool_short.lower() in ("agy", "antigravity") else f"Antigravity · {tool_short}"
        return "Antigravity", label
    if "mcp__claude" in lname or "claude" in lname:
        label = "Claude Code MCP" if tool_short.lower() in ("claude", "claude_code") else f"Claude Code · {tool_short}"
        return "claude", label
    if "kimi" in lname:
        label = "Kimi MCP" if tool_short.lower() in ("kimi", "kimi_cli", "kimi_code") else f"Kimi · {tool_short}"
        return "kimi", label
    if "codex" in lname:
        label = "Codex MCP" if tool_short.lower() == "codex" else f"Codex · {tool_short}"
        return "codex", label
    if "qwen" in lname:
        label = "Qwen MCP" if tool_short.lower() == "qwen" else f"Qwen · {tool_short}"
        return "qwen", label
    if "gemini" in lname:
        label = "Gemini MCP" if tool_short.lower() == "gemini" else f"Gemini · {tool_short}"
        return "gemini", label

    return None


def _parse_arguments(raw_args: Any) -> Dict[str, Any]:
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str):
        s = raw_args.strip()
        if not s:
            return {}
        try:
            decoded = json.loads(s)
            if isinstance(decoded, dict):
                return decoded
            return {"input": decoded}
        except Exception:
            return {"input": s}
    return {}


def _extract_prompt(args: Dict[str, Any]) -> str:
    for key in ("prompt", "message", "task", "input", "query", "instructions"):
        val = args.get(key)
        if val:
            return val if isinstance(val, str) else json.dumps(val, ensure_ascii=False)
    if args:
        return json.dumps(args, ensure_ascii=False)
    return ""


def _parse_output_status(output_text: str) -> str:
    s = (output_text or "").strip()
    if not s:
        return "done"
    low = s.lower()
    if low.startswith("error:") or low.startswith("failed:"):
        return "failed"
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            if obj.get("isError") is True or obj.get("error"):
                return "failed"
    except Exception:
        pass
    return "done"


def _compute_duration_sec(started_at: Optional[str], ended_at: Optional[str]) -> Optional[float]:
    if not started_at or not ended_at:
        return None
    s_dt = store.parse_iso(started_at)
    e_dt = store.parse_iso(ended_at)
    if s_dt.timestamp() <= 0 or e_dt.timestamp() <= 0:
        return None
    return round(max(0.0, (e_dt - s_dt).total_seconds()), 3)


def _agent_events(records):
    """Index by rollout position. A receipt acknowledges dispatch, not completion."""
    replies = {}
    last_close = -1
    for idx, rec in enumerate(records):
        p = rec.get("payload")
        if not isinstance(p, dict):
            continue
        if rec.get("type") == "event_msg" and p.get("type") in ("task_complete", "turn_aborted"):
            last_close = idx
        if rec.get("type") != "response_item" or p.get("type") != "agent_message":
            continue
        author = p.get("author")
        if not isinstance(author, str) or not author.startswith("/root/") or p.get("recipient") != "/root":
            continue
        content = p.get("content")
        if isinstance(content, list):
            content = "\n".join(part["text"] for part in content
                                if isinstance(part, dict) and isinstance(part.get("text"), str))
        if not isinstance(content, str):
            continue
        header, sep, body = content.replace("\r\n", "\n").partition("\nPayload:")
        fields = dict(line.split(": ", 1) for line in header.splitlines() if ": " in line)
        if not sep or fields.get("Sender") != author or fields.get("Task name") != "/root":
            continue
        kind = fields.get("Message Type")
        if kind in ("FINAL_ANSWER", "MESSAGE"):
            replies.setdefault(author, []).append((idx, kind, rec.get("timestamp"), body.strip()))
    return replies, last_close


def _apply_agent_events(spawns, records):
    if not spawns:
        return
    replies, last_close = _agent_events(records)
    # A later spawn with the same name owns subsequent messages, even across turns.
    next_spawn = {}
    for idx, node, name in reversed(spawns):
        receipt = node["log_text"]
        node["agent_receipt"] = receipt
        data = _parse_arguments(receipt)
        path = str(data.get("task_name") or name or "").strip()
        if path and not path.startswith("/"):
            path = "/root/" + path
        limit = next_spawn.get(path, len(records))
        if node["status"] == "failed" or str(data.get("status")).lower() in ("error", "failed"):
            node.update(agent_phase="failed", status="failed")
            continue
        next_spawn[path] = idx
        # Some older integrations return an explicit inline result.
        inline = data.get("result") or data.get("summary")
        if isinstance(inline, str) and inline.strip() and data.get("status") in ("done", "completed", "ok"):
            node.update(agent_phase="returned", log_text=inline.strip())
            continue
        node.update(agent_phase="dispatched", status="running", ended_at=None,
                    duration_sec=None, log_text="")
        for pos, kind, timestamp, body in replies.get(path, ()):
            if not idx < pos < limit:
                continue
            if kind == "FINAL_ANSWER":
                node.update(agent_phase="returned", status="done", ended_at=timestamp,
                            duration_sec=_compute_duration_sec(node["started_at"], timestamp),
                            log_text=body)
                break
            node.update(agent_phase="running", log_text=body)
        if node["status"] == "running" and (last_close > idx or limit < len(records)):
            node.update(status="unknown", agent_phase="unknown")


def parse_rollout(
    rollout_path: Path,
    db_titles: Optional[Dict[str, str]] = None,
) -> Optional[Dict[str, Any]]:
    """Parse one Codex rollout jsonl into structured session/canvas/node data.

    Only collaboration turns create canvases. Standalone chats keep session totals.
    """
    records = agy_sync._read_jsonl(rollout_path)
    if not records:
        return None

    raw_session_id = ""
    session_created_at = ""
    is_subagent = False
    is_exec = False

    # Pre-index function_call_output by call_id
    outputs_by_call_id: Dict[str, Tuple[Optional[str], str]] = {}
    for rec in records:
        rtype = rec.get("type")
        payload = rec.get("payload")
        if not isinstance(payload, dict):
            payload = {}

        if rtype == "session_meta" and not raw_session_id:
            raw_session_id = str(payload.get("id") or "").strip()
            session_created_at = str(payload.get("timestamp") or rec.get("timestamp") or "").strip()
            source = payload.get("source")
            is_exec = source == "exec" or payload.get("originator") == "codex_exec"
            if isinstance(source, dict) and "subagent" in source:
                is_subagent = True
        elif rtype == "response_item" and payload.get("type") == "function_call_output":
            call_id = str(payload.get("call_id") or "").strip()
            if call_id:
                out_raw = payload.get("output")
                out_text = (
                    out_raw
                    if isinstance(out_raw, str)
                    else json.dumps(out_raw, ensure_ascii=False) if out_raw is not None else ""
                )
                outputs_by_call_id[call_id] = (rec.get("timestamp"), out_text.strip())

    if is_subagent:
        return None

    turns: List[Dict[str, Any]] = []
    current_turn: Optional[Dict[str, Any]] = None
    first_user_title = ""
    last_user_text = ""
    spawns = []
    followups = []
    # A controller can be busy without a canvas. Only observe lifecycle events
    # in this existing parse, never infer its completion from a worker receipt.
    activity = {"state": "unknown"}
    closes = {"task_complete": "done", "turn_aborted": "stop", "task_failed": "error"}

    for idx, rec in enumerate(records):
        rtype = rec.get("type")
        ts = rec.get("timestamp") or store.utc_now_iso()
        payload = rec.get("payload")
        if not isinstance(payload, dict):
            payload = {}

        # Detect user message -> start a new turn
        user_text = ""
        if rtype == "event_msg" and payload.get("type") == "user_message":
            user_text = _clean_user_text(str(payload.get("message") or ""))
        elif rtype == "response_item" and payload.get("type") == "message" and payload.get("role") == "user":
            user_text = _extract_message_text(payload.get("content"))

        event = payload.get("type") if rtype == "event_msg" else None
        if event == "task_started" or (user_text and activity["state"] != "run"):
            activity = dict(state="run", started_at=ts)
            followups.clear()
        elif isinstance(event, str) and event in closes:
            activity.update(state=closes[event], ended_at=ts)
        elif (rtype == "response_item" and payload.get("role") == "assistant"
              and payload.get("phase") == "final_answer"):
            activity.update(state="done", ended_at=ts)

        if user_text:
            if not first_user_title:
                first_user_title = _compact_summary(user_text, 32)
            # Deduplicate identical user_text emitted back-to-back by event_msg + response_item
            if current_turn is not None and user_text == last_user_text and not current_turn["nodes"]:
                continue
            last_user_text = user_text
            turn_idx = len(turns) + 1
            current_turn = {
                "turn_idx": turn_idx,
                "user_text": user_text,
                "summary": _compact_summary(user_text, 28) or f"回合 {turn_idx}",
                "created_at": ts,
                "nodes": [],
            }
            turns.append(current_turn)
            continue

        if rtype == "response_item" and payload.get("type") == "function_call":
            fn_name = str(payload.get("name") or "").strip()
            args = _parse_arguments(payload.get("arguments"))
            if fn_name.lower().split("__")[-1] == "followup_task" and args.get("target"):
                # Reusing an existing Codex agent does not create a second
                # canvas node. Match its own receipt and final message.
                call = str(payload.get("call_id") or "").strip()
                ended, output = outputs_by_call_id.get(call, (None, ""))
                followups.append((idx, dict(started_at=ts, ended_at=ended, log_text=output,
                                            status=_parse_output_status(output)), args["target"]))
                continue
            classified = _classify_function_call(fn_name, args)
            if classified is None:
                continue

            cli_key, label = classified
            if current_turn is None:
                current_turn = {
                    "turn_idx": 1,
                    "user_text": "",
                    "summary": "回合 1",
                    "created_at": ts,
                    "nodes": [],
                }
                turns.append(current_turn)

            call_id = str(payload.get("call_id") or "").strip()
            started_at = ts
            if call_id and call_id in outputs_by_call_id:
                ended_at, log_text = outputs_by_call_id[call_id]
                status = _parse_output_status(log_text)
            else:
                ended_at = None
                log_text = ""
                status = "running"

            safe_call = re.sub(r"[^a-zA-Z0-9_-]", "", call_id)[:16]
            node_id = f"call_{safe_call}" if safe_call else f"call_{idx}"
            current_turn["nodes"].append(
                {
                    "node_id": node_id,
                    "cli": cli_key,
                    "label": label,
                    "prompt": _extract_prompt(args),
                    "command": f"function_call({fn_name})",
                    "status": status,
                    "started_at": started_at,
                    "ended_at": ended_at,
                    "duration_sec": _compute_duration_sec(started_at, ended_at),
                    "log_text": log_text,
                }
            )

            if fn_name.lower() == "spawn_agent" or fn_name.lower().endswith("__spawn_agent"):
                spawns.append((idx, current_turn["nodes"][-1], args.get("task_name")))

    _apply_agent_events(spawns, records)
    if followups:
        _apply_agent_events(followups, records)
        # Explicit allowlist: don't persist task text, agent replies or tool
        # arguments in controller activity, even for a failed call.
        activity["followups"] = [
            dict(seq=idx, status=n["status"], started_at=n["started_at"], ended_at=n["ended_at"])
            for idx, n, _ in followups
        ]
    has_running = any(n["status"] == "running" for turn in turns for n in turn["nodes"])
    valid_turns = [t for t in turns if t["nodes"]]
    # A headless exec may already be accounted for as a dispatched task.
    if not valid_turns and (not first_user_title or is_exec or not raw_session_id):
        return None

    raw_session_id = raw_session_id or rollout_path.stem

    # Deduplicate node_ids within a turn
    for t in valid_turns:
        seen_ids: Dict[str, int] = {}
        for n in t["nodes"]:
            base_id = n["node_id"]
            if base_id in seen_ids:
                seen_ids[base_id] += 1
                n["node_id"] = f"{base_id}_{seen_ids[base_id]}"
            else:
                seen_ids[base_id] = 0

    db_title = (db_titles or {}).get(raw_session_id, "").strip()
    title = db_title or first_user_title or turns[0]["summary"] or f"Codex {raw_session_id[:8]}"
    created_at = session_created_at or records[0].get("timestamp") or turns[0]["created_at"]
    updated_at = records[-1].get("timestamp") or created_at
    samples = context_samples.collect("Codex", records)
    activity.update(thread=raw_session_id, updated_at=updated_at,
                    named=bool(db_title and not any(db_title in t["user_text"] for t in turns)),
                    context=samples[-1] if samples else None)

    return {
        "raw_id": raw_session_id,
        "session_id": f"codex_{raw_session_id[:12]}",
        "title": title,
        "initiator": "Codex",
        "created_at": created_at,
        "updated_at": updated_at,
        "has_running": has_running,
        "turns": valid_turns,
        "controller_activity": activity,
        "controller_usage": native_usage.from_records("Codex", records, diagnostics=True),
    }


def _upsert_session(parsed: Dict[str, Any]) -> bool:
    """Idempotently create or update session.json while preserving `pinned` and `custom_title`."""
    sid = parsed["session_id"]
    sdir = store._session_dir(sid)
    sfile = sdir / "session.json"
    changed = False

    with store._file_lock(sdir / ".lock"):
        if sfile.exists():
            existing = store._read_json(sfile)
            new_data = dict(existing)
            new_data["pinned"] = bool(existing.get("pinned", False))
            if not existing.get("custom_title"):
                new_data["title"] = parsed["title"]
            new_data["controller_usage"] = parsed["controller_usage"]
            new_data["controller_activity"] = parsed["controller_activity"]
            new_data["initiator"] = "Codex"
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
                "initiator": "Codex",
                "pinned": False,
                "custom_title": False,
                "created_at": parsed["created_at"],
                "updated_at": parsed["updated_at"],
            }
            store._atomic_write_json(sfile, data)
            changed = True

    return changed


def sync_codex_sessions(
    limit: int = 25,
    sessions_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Scan Codex rollout jsonl files and incrementally sync into CLI Mesh store."""
    sdir_root = (
        Path(sessions_dir).expanduser().resolve()
        if sessions_dir
        else get_codex_sessions_dir()
    )
    home_str = str(store.get_home())
    sdir_str = str(sdir_root)

    stats: Dict[str, Any] = {
        "ok": True,
        "sessions_dir": sdir_str,
        "scanned_files": 0,
        "skipped_unchanged": 0,
        "skipped_empty": 0,
        "synced_sessions": 0,
        "updated_sessions": 0,
        "synced_canvases": 0,
        "synced_nodes": 0,
        "changed": False,
    }

    candidates: List[Tuple[int, Path]] = []
    for fpath in sdir_root.rglob("*.jsonl"):
        if not fpath.is_file():
            continue
        try:
            st = fpath.stat()
        except OSError:
            continue
        candidates.append((st.st_mtime_ns, fpath))

    candidates.sort(key=lambda item: item[0], reverse=True)
    selected = candidates[:limit] if limit > 0 else candidates
    stats["scanned_files"] = len(selected)
    db_titles = codex_titles.load(sdir_root)

    any_changed = False

    for mtime_ns, fpath in selected:
        cache_key = (home_str, sdir_str, str(fpath))
        with _CACHE_LOCK:
            cached = _MTIME_CACHE.get(cache_key)
        if cached is not None:
            cached_mtime, cached_raw_id, cached_db_title = cached
            current_db_title = db_titles.get(cached_raw_id, "") if cached_raw_id else ""
            if cached_mtime == mtime_ns and cached_db_title == current_db_title:
                stats["skipped_unchanged"] += 1
                continue

        parsed = parse_rollout(fpath, db_titles=db_titles)
        if parsed is None:
            stats["skipped_empty"] += 1
            with _CACHE_LOCK:
                _MTIME_CACHE[cache_key] = (mtime_ns, "", "")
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

            if agy_sync._upsert_canvas(sid, cid, cname, turn["created_at"], turn_updated):
                session_changed = True
            stats["synced_canvases"] += 1

            # Root node (layer=0, cli="Codex")
            if agy_sync._upsert_node(
                sid,
                cid,
                "root",
                parent_ids=[],
                layer=0,
                cli="Codex",
                label="Codex 主控",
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
                if agy_sync._upsert_node(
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
                    agent_phase=n.get("agent_phase"),
                    agent_receipt=n.get("agent_receipt"),
                ):
                    session_changed = True
                stats["synced_nodes"] += 1

        stats["synced_sessions"] += 1
        if session_changed:
            stats["updated_sessions"] += 1
            any_changed = True

        actual_raw_id = parsed["raw_id"]
        actual_db_title = db_titles.get(actual_raw_id, "")
        with _CACHE_LOCK:
            # Codex replies are appended to the same file. Idle polls need not reparse it.
            _MTIME_CACHE[cache_key] = (mtime_ns, actual_raw_id, actual_db_title)

    # Sync Codex sidebar names onto any existing codex_* sessions (even MCP-only ones)
    try:
        if db_titles:
            prefix_titles = codex_titles.by_prefix(db_titles)
            sessions_root = store.get_home() / "sessions"
            if sessions_root.exists():
                for entry in list(sessions_root.iterdir()):
                    if not entry.is_dir() or not entry.name.startswith("codex_"):
                        continue
                    prefix = entry.name[6:18]
                    db_title = prefix_titles.get(prefix)
                    if not db_title:
                        continue
                    sfile = entry / "session.json"
                    if not sfile.exists():
                        continue
                    with store._file_lock(entry / ".lock"):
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
        store.notify_change("codex_sync")

    return stats

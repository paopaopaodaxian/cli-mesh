"""Read-only projection of native controller requests, never scheduler nodes."""
from functools import lru_cache

from . import agy_sync, codex_sync, native_usage
from .native_usage import count


def _text(value):
    return value if isinstance(value, str) else ""


def _question(r, p):
    if r.get("type") == "USER_INPUT":
        return agy_sync._extract_user_text(_text(r.get("content")))
    if r.get("type") == "event_msg" and p.get("type") == "user_message":
        return codex_sync._clean_user_text(_text(p.get("message")))
    if r.get("type") == "response_item" and p.get("role") == "user" and p.get("type") == "message":
        return codex_sync._extract_message_text(p.get("content"))
    return ""


def _request(u, at, model, *, agy=False, snapshot=False):
    cached = u.get("cache_read_tokens" if agy else "cached_input_tokens")
    inputs = count(u.get("input_tokens")) + (count(cached) if agy else 0)
    outputs = count(u.get("output_tokens"))
    total = inputs + outputs if agy else count(u.get("total_tokens"))
    return dict(at=at, model=model, total_tokens=total, input_tokens=inputs, output_tokens=outputs,
                cached_tokens=cached if type(cached) is int and 0 <= cached <= inputs else None,
                snapshot=snapshot)


def _summary(turn):
    rows = turn["requests"]
    for key in ("input_tokens", "output_tokens", "cached_tokens", "total_tokens"):
        values = [r[key] for r in rows]
        turn[key] = sum(values) if values and None not in values else None
    turn["model"] = ", ".join(dict.fromkeys(r["model"] for r in rows if r["model"])) or turn["model"]
    end = turn["ended_at"] or (rows[-1]["at"] if rows else "")
    turn["duration_sec"] = agy_sync._compute_duration_sec(turn["started_at"], end) or None


def project(controller, records):
    """Aggregate only deltas when available. Never combine snapshots with deltas."""
    agy = controller == "Antigravity"
    usage = native_usage.from_records(controller, records, diagnostics=True)
    turns, ids, first_by_id = [], {}, {}
    current = None
    native_id = model = previous_question = previous_kind = ""
    deltas, snapshots = [], []
    last_snapshot = None
    reset = False
    for r in records:
        kind = r.get("type")
        p = r.get("payload")
        p = p if isinstance(p, dict) else {}
        event = p.get("type") if kind == "event_msg" else None
        at = _text(r.get("created_at" if agy else "timestamp"))
        tid = _text(p.get("turn_id"))
        if kind == "turn_context" or event == "task_started":
            if event == "task_started" or (tid and native_id and tid != native_id):
                current = None
                native_id = tid
            elif tid and not native_id:
                native_id = tid
                if current:
                    ids[tid] = first_by_id[tid] = current
            model = _text(p.get("model")) or model
        question = _question(r, p)
        if question or (agy and kind == "USER_INPUT" and r.get("media")):
            # Codex can emit both a response_item and a user_message for one input.
            if (current and not agy and previous_kind and kind != previous_kind
                    and question == previous_question and not current["ended_at"]):
                previous_kind = ""
                continue
            previous_question, previous_kind = question, kind
            question = question.rsplit("## My request:", 1)[-1].strip() or "附件提问"
            current = dict(number=len(turns) + 1, started_at=at, ended_at="", model=model,
                           summary=agy_sync._compact_summary(question, 96), requests=[])
            turns.append(current)
            if native_id:
                ids[native_id] = current
                first_by_id.setdefault(native_id, current)
            continue
        if event in ("task_complete", "turn_aborted"):
            owner = ids.get(tid, current)
            if owner:
                owner["ended_at"] = at
            if owner is current:
                current = None
                native_id = ""
            continue
        if agy and kind == "PLANNER_RESPONSE":
            row = _request(r, at, _text(r.get("model")), agy=True)
            if current:
                current["ended_at"] = "" if r.get("tool_calls") else at
            if row["total_tokens"]:
                deltas.append((current, row))
        elif kind == "token_usage_record":
            previous_kind = ""
            u = p.get("usage")
            if not isinstance(u, dict) or not count(u.get("total_tokens")):
                continue
            # Compaction can be recorded before the user message for the same turn.
            owner = ids.get(tid, tid) if tid and (native_id or ids) else current
            row = _request(u, at, _text(p.get("model")) or model)
            deltas.append((owner, row))
        elif event == "token_count":
            info = p.get("info")
            u = info.get("total_token_usage") if isinstance(info, dict) else None
            if not isinstance(u, dict) or not count(u.get("total_tokens")):
                continue
            previous_kind = ""
            snap = _request(u, at, model, snapshot=True)
            row = snap.copy()
            if last_snapshot:
                for key in ("total_tokens", "input_tokens", "output_tokens", "cached_tokens"):
                    if snap[key] is None or last_snapshot[key] is None:
                        row[key] = None
                    else:
                        row[key] -= last_snapshot[key]
                        if row[key] < 0:
                            reset = True
            last_snapshot = snap
            if row["total_tokens"] > 0:
                snapshots.append((current, row))

    for owner, row in deltas or ([] if reset else snapshots):
        if isinstance(owner, str):
            owner = first_by_id.get(owner)
        if owner:
            owner["requests"].append(row)
    for turn in turns:
        _summary(turn)
    assigned = sum(t["total_tokens"] or 0 for t in turns)
    return dict(turns=turns, usage=usage, unassigned_tokens=(usage or {}).get("total_tokens", 0) - assigned)


@lru_cache(maxsize=8)
def _load(controller, path, inode, mtime, size):
    # Cache compact projections only, keyed by the log revision. No prompt files.
    return project(controller, agy_sync._read_jsonl(path))


def for_session(sid):
    match = native_usage.locate(sid)
    if match:
        controller, path = match
        try:
            st = path.stat()
            return _load(controller, path, st.st_ino, st.st_mtime_ns, st.st_size)
        except OSError:
            pass
    return None

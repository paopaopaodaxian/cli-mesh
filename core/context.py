"""Lightweight, per-conversation context estimates, separate from billing totals."""
from functools import lru_cache
from pathlib import Path

from . import context_samples, deepseek_sessions, kimi_sessions, native_usage, store


@lru_cache(maxsize=32)
def _recent(controller, path, stamp):
    needles = (b"PLANNER_RESPONSE",) if controller == "Antigravity" else (b"token_count", b"turn_context")
    return context_samples.collect(controller, native_usage.events(path, needles, tail=8 * 1024 * 1024))


def _samples(sid):
    match = native_usage.locate(sid)
    if match:
        controller, path = match
        try:
            st = path.stat()
            return _recent(controller, path, (st.st_ino, st.st_mtime_ns, st.st_size))
        except OSError:
            pass
    return []


def _reference(sid, model):
    try:
        ref = store._read_json(store._session_dir(sid) / 'context_limit.json')
        if isinstance(ref, dict) and ref.get("model") == model and model:
            return native_usage.count(ref.get("limit")) or None
    except (OSError, ValueError):
        pass
    return None


def calibrate(sid, data):
    folder = store._session_dir(sid)
    if not (folder / "session.json").is_file():
        raise FileNotFoundError("对话不存在")
    rows = _samples(sid)
    model = data.get("model")
    if (not rows or not sid.startswith("agy_") or not model or model != rows[-1]["model"]
            or rows[-1]["limit"]):
        raise ValueError("当前模型或读数已变化，请刷新后重试")
    limit = data.get("limit")
    if "limit" not in data or (limit is not None and
            (type(limit) is not int or not 1000 <= limit <= 100_000_000)):
        raise ValueError("请填写有效的上下文上限")
    with store._file_lock(folder / ".lock"):
        store._atomic_write_json(folder / "context_limit.json",
                                 dict(model=model, limit=limit, updated_at=store.utc_now_iso()))
    return report(sid)


def _controller(sid):
    rows = _samples(sid)
    if not rows:
        return None
    row = rows[-1]
    manual = sid.startswith("agy_") and bool(row["model"]) and not row["limit"]
    limit = row["limit"] or (_reference(sid, row["model"]) if manual else None)
    ratio = row["used"] / limit if limit else None
    level = None if ratio is None else sum(ratio >= t for t in (.5, .7, .85))
    return dict(row, limit=limit, editable=manual, level=level,
                limit_source="native" if row["limit"] else "reference" if limit else None,
                trend=[s["used"] for s in rows])


def _positive(value):
    return value if type(value) is int and value > 0 else None


def _metric(primary, secondary, key):
    for source in (primary, secondary):
        if key in source:
            return native_usage.count(source.get(key)) or None
    return None


def _reported(primary, secondary):
    for source in (primary, secondary):
        if "total_tokens" in source:
            value = source.get("total_tokens")
            return value if type(value) is int and value >= 0 else None
    return None


def _lanes(sid, detail, cli="kimi"):
    # Join only current, successfully indexed runs, never recover a previous
    # session's measurements by guessing from a node count or directory name.
    indexes = {}
    for path in (store._session_dir(sid) / ("." + cli)).glob("*/*.json"):
        try:
            rec = store._read_json(path)
            if isinstance(rec, dict) and isinstance(rec.get("id"), str) and rec["id"]:
                indexes[rec["id"]] = rec
        except (OSError, ValueError, RecursionError):
            continue
    output = []
    for canvas in detail["canvases"]:
        for node in canvas["nodes"]:
            if node.get("cli") != cli:
                continue
            info = node.get(f"{cli}_session")
            if cli == "kimi":
                if not isinstance(info, dict) or not info.get("lane"):
                    continue
                current = node.get("status") == "running"
                rec = indexes.get(info.get("id")) or {}
                turn = native_usage.count(info.get("turn"))
                if not current and (not turn or rec.get("turn") != turn or node["status"] != "done"):
                    continue
                tokens = native_usage.count(rec.get("context")) or None
                turns = native_usage.count(rec.get("max_turns")) or kimi_sessions._limit("TURNS", 8)
                maximum = native_usage.count(rec.get("max_tokens")) or kimi_sessions._limit("TOKENS", 48000)
                output.append(dict(lane=info["lane"], turn=turn, mode=info.get("mode"),
                                   directory=Path(node.get("cwd") or ".").name,
                                   task=(node.get("label") or "")[:65],
                                   at=node.get("started_at") or "", running=current,
                                   context=tokens, max_turns=turns, max_tokens=maximum,
                                   rotate=not current and (turn >= turns or (tokens or 0) >= maximum)))
                continue
            if (not isinstance(info, dict) or not isinstance(info.get("lane"), str)
                    or not info["lane"] or info.get("mode") not in ("new", "reused", "rotated")):
                continue
            if info.get("mode") == "rotated" and info.get("turn") != 1:
                continue
            current = node.get("status") == "running"
            turn = info.get("turn")
            if type(turn) is not int or turn <= 0:
                continue
            ident = info.get("id")
            rec = indexes.get(ident, {}) if isinstance(ident, str) and ident else {}
            if not current:
                if (node.get("status") != "done" or not isinstance(ident, str) or not ident
                        or rec.get("turn") != turn):
                    continue
            elif info.get("mode") == "reused" and (not isinstance(ident, str) or not ident):
                continue
            primary, secondary = (info, rec) if current else (rec, info)
            tokens = _metric(primary, secondary, "context")
            total = _reported(primary, secondary)
            turns = (_positive(primary.get("max_turns")) or _positive(secondary.get("max_turns"))
                     or deepseek_sessions._limit("TURNS", 8))
            maximum = (_positive(primary.get("max_tokens")) or _positive(secondary.get("max_tokens"))
                       or deepseek_sessions._limit("TOKENS", deepseek_sessions.DEFAULT_TOKENS))
            output.append(dict(lane=info["lane"], turn=turn, mode=info.get("mode"),
                               directory=Path(node.get("cwd") or ".").name,
                               task=(node.get("label") or "")[:65],
                               at=node.get("started_at") or "", running=current,
                               context=tokens, max_turns=turns, max_tokens=maximum,
                               rotate=not current and (turn >= turns or (tokens or 0) >= maximum),
                               total_tokens=total,
                               reuses=max(0, turn - (2 if current else 1))))
    return sorted(output, key=lambda r: (r["running"], r["at"]), reverse=True)


def report(sid, detail=None):
    detail = detail or store.get_session_detail(sid, include_logs=False)
    return dict(controller=_controller(sid), kimi=_lanes(sid, detail),
                deepseek=_lanes(sid, detail, "deepseek"))

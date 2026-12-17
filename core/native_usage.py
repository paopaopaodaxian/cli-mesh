"""Read only metering fields. Controller totals include work outside Mesh."""
from __future__ import annotations

import json
import re
from pathlib import Path


def count(x):
    return x if type(x) is int and x >= 0 else 0


def events(path, needles, *, tail=None):
    with path.open("rb") as f:
        if tail and f.seek(0, 2) > tail:
            f.seek(-tail, 2)
            f.readline()
        else:
            f.seek(0)
        for line in f:
            if not any(k in line for k in needles):
                continue
            try:
                record = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(record, dict):
                yield record


def read(controller, path):
    models = set()
    total = inputs = outputs = cached = 0
    if controller == "Codex":
        # Each event repeats a cumulative snapshot; never sum the snapshots.
        for r in events(Path(path), (b'token_count', b'turn_context')):
            p = r.get("payload")
            if not isinstance(p, dict):
                continue
            if r.get("type") == "turn_context" and isinstance(p.get("model"), str):
                models.add(p["model"])
            if r.get("type") != "event_msg" or p.get("type") != "token_count":
                continue
            info = p.get("info")
            u = info.get("total_token_usage") if isinstance(info, dict) else None
            if not isinstance(u, dict) or not count(u.get("total_tokens")):
                continue
            total = count(u["total_tokens"])
            inputs = count(u.get("input_tokens"))
            outputs = count(u.get("output_tokens"))
            cached = count(u.get("cached_input_tokens"))
    elif controller == "Antigravity":
        for r in events(Path(path), (b'PLANNER_RESPONSE',)):
            if r.get("type") != "PLANNER_RESPONSE":
                continue
            if isinstance(r.get("model"), str):
                models.add(r["model"])
            cache = count(r.get("cache_read_tokens"))
            cached += cache
            inputs += count(r.get("input_tokens")) + cache
            outputs += count(r.get("output_tokens"))
        total = inputs + outputs
    if total:
        return dict(source="actual", model=", ".join(sorted(models)) or controller,
                    input_tokens=inputs, output_tokens=outputs,
                    total_tokens=total, cached_tokens=cached)


def locate(sid):
    from . import agy_sync, codex_sync
    match = re.fullmatch(r"(codex|agy)_([a-fA-F0-9-]{12})", sid)
    if not match:
        return None
    kind, prefix = match.groups()
    if kind == "codex":
        base = codex_sync.get_codex_sessions_dir()
        candidates = base.rglob(f"*-{prefix}*.jsonl")
        controller = "Codex"
    else:
        base = agy_sync.get_brain_dir()
        candidates = base.glob(prefix + "*/.system_generated/logs/transcript.jsonl")
        controller = "Antigravity"
    try:
        files = [p for p in candidates if p.is_file() and p.resolve().is_relative_to(base.resolve())]
        if len(files) == 1:
            return controller, files[0]
    except OSError:
        return None


def for_session(sid):
    match = locate(sid)
    if match:
        try:
            return read(*match)
        except OSError:
            pass
    return None

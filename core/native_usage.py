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


def _observe(stats, context, cached):
    stats["requests"] += 1
    stats["max_context"] = max(stats["max_context"], context)
    if context > 0 and cached == 0:
        stats["cold_requests"] += 1
        stats["cold_input_tokens"] += context


def read(controller, path, *, diagnostics=False):
    needles = ((b'token_count', b'turn_context', b'token_usage_record')
               if controller == "Codex" else (b'PLANNER_RESPONSE',))
    return from_records(controller, events(Path(path), needles), diagnostics=diagnostics)


def from_records(controller, records, *, diagnostics=False):
    """Share one metering rule between native sync snapshots and on-demand reports."""
    models = set()
    total = inputs = outputs = cached = 0
    cache_stats = dict(requests=0, cold_requests=0, cold_input_tokens=0, max_context=0)
    if controller == "Codex":
        delta_total = delta_inputs = delta_outputs = delta_cached = 0
        has_deltas = False
        # Each old event repeats a cumulative snapshot; never sum the snapshots.
        for r in records:
            p = r.get("payload")
            if not isinstance(p, dict):
                continue
            kind = r.get("type")
            if kind in ("turn_context", "token_usage_record") and isinstance(p.get("model"), str):
                models.add(p["model"])
            if kind == "token_usage_record":
                u = p.get("usage")
                if not isinstance(u, dict) or not count(u.get("total_tokens")):
                    continue
                if type(u.get("cached_input_tokens")) is int and u["cached_input_tokens"] >= 0:
                    _observe(cache_stats, count(u.get("input_tokens")), u["cached_input_tokens"])
                has_deltas = True
                delta_total += count(u["total_tokens"])
                delta_inputs += count(u.get("input_tokens"))
                delta_outputs += count(u.get("output_tokens"))
                delta_cached += count(u.get("cached_input_tokens"))
                continue
            if kind != "event_msg" or p.get("type") != "token_count":
                continue
            info = p.get("info")
            u = info.get("total_token_usage") if isinstance(info, dict) else None
            if not isinstance(u, dict) or not count(u.get("total_tokens")):
                continue
            total = count(u["total_tokens"])
            inputs = count(u.get("input_tokens"))
            outputs = count(u.get("output_tokens"))
            cached = count(u.get("cached_input_tokens"))
        if has_deltas:
            total, inputs, outputs, cached = delta_total, delta_inputs, delta_outputs, delta_cached
    elif controller == "Antigravity":
        for r in records:
            if r.get("type") != "PLANNER_RESPONSE":
                continue
            if isinstance(r.get("model"), str):
                models.add(r["model"])
            uncached = count(r.get("input_tokens"))
            cache = count(r.get("cache_read_tokens"))
            context = uncached + cache
            cached += cache
            inputs += context
            outputs += count(r.get("output_tokens"))
            _observe(cache_stats, context, cache)
        total = inputs + outputs
    if total:
        result = dict(source="actual", model=", ".join(sorted(models)) or controller,
                      input_tokens=inputs, output_tokens=outputs,
                      total_tokens=total, cached_tokens=cached)
        if cache_stats["requests"] and (controller == "Antigravity" or diagnostics):
            result["cache_stats"] = cache_stats
        return result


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
            return read(*match, diagnostics=True)
        except OSError:
            pass
    return None

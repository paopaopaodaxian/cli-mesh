"""Read-only projection of Mesh's file store for the floating status bar.

The native importers own transcript parsing. This endpoint never opens logs,
calls a provider, or mutates a node (including a worker which looks stale).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import os
import re
import shlex
import threading
import time
from itertools import chain
from pathlib import Path
from typing import NamedTuple

from . import checks, issues, store


_HOUR = 3_600_000
# A running process is authoritative regardless of its age. Without one we
# cannot assume an old, unterminated transcript is running indefinitely.
_SILENCE = 30 * 60_000
_LIVE = ("run", "queue", "merge")
_STATES = {
    "running": "run", "queued": "queue", "review": "wait", "blocked": "error",
    "failed": "error", "done": "done", "stopped": "stop", "cancelled": "stop",
    "canceled": "stop", "aborted": "stop", "interrupted": "stop",
}
_JOBS = {
    "run": "正在处理", "done": "已完成", "wait": "等待人工确认", "queue": "等待执行",
    "error": "执行失败", "verify": "验收异常", "unknown": "状态未知",
    "stop": "已停止", "merge": "主控正在汇总", "passed": "已转交 Kimi",
}
_AGENTS = {"agy", "codex", "kimi", "claude", "deepseek", "gemini", "qwen", "shell"}
_PRIVATE = re.compile(
    r"[/\\@<>\x00-\x1f]|(?:password|passwd|secret|token\s*[:=]|api[-_ ]?key|bearer\s|"
    r"(?<![a-z0-9])sk[-_]|gh[pousr]_|github_pat_|AKIA|密钥|口令|密码|验证码)|[a-z0-9]{30,}|\d{9,}", re.I)
_LOCK = threading.Lock()
_cache = {}


class _Session(NamedTuple):
    stamp: tuple
    seq: int
    checked: float
    head: dict
    nodes: dict


def _ms(value):
    if not isinstance(value, str):
        return None
    return max(0, round(store.parse_iso(value).timestamp() * 1000)) or None


def _dict(value):
    return value if isinstance(value, dict) else {}


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _percent(used, limit):
    if _count(used) is not None and _count(limit):
        return min(100, round(used * 100 / limit))


def _agent(raw, default="mesh"):
    name = str(raw or "").lower().replace(" ", "").replace("-", "")
    if name.startswith("subagent:"):
        return "agy"
    name = {"antigravity": "agy", "claudecode": "claude", "kimicli": "kimi",
            "kimicode": "kimi"}.get(name, name)
    return name if name in _AGENTS else default


def _label(text):
    if not isinstance(text, str) or _PRIVATE.search(text) or len(text) > 96:
        return ""
    text = " ".join(text.split())
    return text if len(text) <= 32 else text[:31] + "…"


def _id(raw):
    # Keep normal Mesh IDs usable for navigation. A user can also choose
    # arbitrary node IDs, so never echo an unsafe string as a routing key.
    raw = str(raw or "")
    if (re.fullmatch(r"[\w.-]{1,128}", raw) and
            (not _PRIVATE.search(raw) or re.fullmatch(r"[0-9a-fA-F-]{24,64}", raw))):
        return raw
    return "id_" + hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:20]


def _folders(path):
    try:
        with os.scandir(path) as entries:
            return [Path(e.path) for e in entries if e.is_dir(follow_symlinks=False)]
    except OSError:
        return []


def _read(path):
    try:
        return _dict(store._read_json(path)) if not path.is_symlink() else {}
    except (ValueError, OSError, RecursionError):
        return {}


def _status(meta):
    if issues.resolved(meta):
        return "done", "异常已处理"
    if meta.get("partial_check") or checks.verification_issue(meta):
        return "verify", "部分通过" if meta.get("partial_check") else "验收异常"
    if meta.get("status") == "blocked":
        return "error", "任务阻塞"
    if meta.get("reason") == "执行进程已中断，请检查产物后手动重跑":
        return "stop", "执行进程已中断"
    if meta.get("status") == "running" and meta.get("workspace_mode") == "integration":
        return "run", "正在集成复验"
    return _STATES.get(str(meta.get("status")), "unknown"), ""


def _child(meta, agent, key, cid, nid):
    state, note = _status(meta)
    start = _ms(meta.get("started_at"))
    end = _ms(meta.get("ended_at"))
    decision = _ms(_dict(meta.get("decision")).get("decided_at"))
    rechecked = _ms(_dict(meta.get("recheck")).get("confirmed_at"))
    if state not in _LIVE:
        end = decision or rechecked or end
    # GC and log truncation can touch updated_at much later than execution.
    updated = (_ms(_dict(meta.get("partial_check")).get("at")) or end
               or _ms(meta.get("updated_at")) or start or _ms(meta.get("created_at")) or 0)
    raw = meta.get("label")
    label = _label(raw)
    if raw == nid or (label and str(meta.get("prompt") or "").strip().startswith(raw.strip())):
        label = ""
    job = " · ".join(filter(None, (label, note))) or _JOBS[state]
    lane = _dict(meta.get(agent + "_session"))
    usage = _dict(meta.get("usage"))
    run = meta.get("run_id") or f"attempt-{_count(meta.get('attempt')) or 1}"
    return dict(id=key, agent=agent, canvas=cid, node=nid, runId=_id(run), job=job,
                state=state, startedAt=start, updatedAt=updated, endedAt=end,
                tokens=_count(usage.get("total_tokens")) if usage.get("source") != "estimated" else None,
                # max_tokens is Mesh's rotation threshold, not a model window.
                context=_percent(lane.get("context"), lane.get("model_context_window")))


def _project_node(folder, sid, native_agent):
    meta = _read(folder / "meta.json")
    if not meta:
        return []
    agent = _agent(meta.get("cli"))
    if (not meta.get("run_id") and meta.get("status") == "done" and
            (folder.name == "root" or (meta.get("layer") == 0 and not meta.get("command")
                                       and agent == native_agent))):
        return []
    cid, nid = _id(folder.parent.parent.name), _id(folder.name)
    key = f"{sid}:{cid}:{nid}"
    owner = tuple(p for p in (meta.get("worker_pid"), meta.get("pid"))
                  if _count(p) and p < 2**31)
    row = _child(meta, agent, key, cid, nid)
    if agent == "agy" and meta.get("run_id") and row["startedAt"]:
        # Only the default AGY adapter's literal -p argument is comparable
        # to a native request. No second pass over logs or historical runs.
        try:
            args = shlex.split(str(meta.get("executed_command") or ""))
        except ValueError:
            args = []
        if len(args) >= 3 and Path(args[0]).name == "agy" and args[-2] == "-p":
            row["_request"] = hashlib.sha256(args[-1].strip().encode()).hexdigest()
    rows = []
    if agent == "kimi" and meta.get("fallback_from") == "deepseek":
        # The scheduler reuses the node directory. Keep DeepSeek's original
        # ID and run ID so even a poll after the hand-off can draw its edge.
        prior = (_count(meta.get("attempt")) or 1) - 1
        for attempt in _folders(folder / "runs"):
            prev = _read(attempt / "meta.json")
            if prev.get("attempt") == prior and prev.get("cli") == "deepseek":
                source = _child(prev, "deepseek", key, cid, nid)
                source.update(state="passed", job=_JOBS["passed"])
                rows.append((source, ()))
                row.update(id=key + ":kimi", handoffFrom=key)
                break
    rows.append((row, owner))
    return rows


def _signature(path):
    st = path.stat(follow_symlinks=False)
    return st.st_ino, st.st_mtime_ns, st.st_size


def _session(folder, info):
    sid = folder.name
    act = _dict(info.get("controller_activity"))
    agent = _agent(info.get("initiator"), _agent(sid.partition("_")[0]))
    title = ""
    # Native fallback titles are literal user messages, including legacy
    # imports. Only explicitly named conversations may publish that field.
    if info.get("custom_title") or act.get("named") or "controller_usage" not in info:
        title = _label(info.get("title"))
    if not title or title == sid:
        created = _ms(info.get("created_at"))
        title = dt.datetime.fromtimestamp(created / 1000).strftime("%m月%d日 %H:%M 的对话") if created else "未命名对话"
    sample = _dict(act.get("context"))
    limit = sample.get("limit")
    if not limit and agent == "agy" and sample.get("model"):
        ref = _read(folder / "context_limit.json")
        if ref.get("model") == sample["model"]:
            limit = ref.get("limit")
    thread = str(act.get("thread") or "")
    if not store._UUID_RE.fullmatch(thread) or sid != f"{agent}_{thread[:12]}":
        thread = None
    state = act.get("state")
    end = _ms(act.get("ended_at"))
    updated = end or _ms(act.get("updated_at")) or _ms(info.get("updated_at")) or 0
    followups = []
    if agent == "codex" and isinstance(act.get("followups"), list):
        for i, task in enumerate(act["followups"], 1):
            seq = _count(_dict(task).get("seq"))
            if seq is None:
                continue
            task = dict(status=task.get("status"), started_at=task.get("started_at"),
                        ended_at=task.get("ended_at"), label=f"继续协作 · 子任务 {i}")
            followups.append(_child(task, "codex", f"{_id(sid)}:followup:{seq}", "", ""))
    return dict(id=_id(sid), agent=agent, thread=thread,
                project=title, children=followups, _request=act.get("mesh_request"),
                state=state if isinstance(state, str) and state in _JOBS else "unknown",
                startedAt=_ms(act.get("started_at")), updatedAt=updated, endedAt=end,
                tokens=_count(_dict(info.get("controller_usage")).get("total_tokens")),
                context=_percent(sample.get("used"), limit))


def _load(folder, previous, now, seq):
    """Cache only compact records. Normal writes atomically replace session.json.
    Periodically reconcile out-of-process edits that bypass session timestamps.
    """
    path = folder / "session.json"
    try:
        stamp = _signature(path)
    except OSError:
        return None
    if previous and previous.stamp == stamp and now - previous.checked < 5:
        if previous.seq == seq:
            return previous
        head = previous.head
    else:
        info = _read(path)
        if not info:
            return None
        head = _session(folder, info)
    prior = previous.nodes if previous else {}
    nodes = {}
    for canvas in _folders(folder / "canvases"):
        for node in _folders(canvas / "nodes"):
            try:
                signature = _signature(node / "meta.json")
            except OSError:
                continue
            seen, entries = prior.get(node, (None, None))
            if seen != signature:
                entries = _project_node(node, head["id"], head["agent"])
            nodes[node] = (signature, entries)
    return _Session(stamp, seq, now, head, nodes)


def _compose(head, nodes, now):
    """A fresh native turn supersedes old receipts, but never a live worker."""
    parent = dict(head)
    parent.pop("_request")
    state, start, updated = head["state"], head["startedAt"], head["updatedAt"]
    if state == "run" and now - updated > _SILENCE:
        state = "unknown"
    children = []
    for source, owner in chain(((c, ()) for c in head["children"]), nodes):
        row = dict(source)
        row.pop("_request", None)
        if row["state"] in _LIVE:
            alive = any(store._is_pid_alive(p) for p in owner)
            native = not owner and (not row["canvas"] or row["canvas"].startswith("turn_"))
            latest = row["updatedAt"]
            if native and state == "run" and latest >= (start or 0):
                latest = max(latest, updated)
            if native and state == "stop" and latest <= updated:
                row.update(state="stop", endedAt=updated, updatedAt=updated)
            elif not alive and (owner or now - latest > _SILENCE):
                row["state"] = "unknown"
            if row["job"] == _JOBS[source["state"]]:
                row["job"] = _JOBS[row["state"]]
        children.append(row)
    if not children and state == "unknown" and not start:
        parent["idle"] = True
    pending = []
    if children:
        latest = max(c["updatedAt"] for c in children)
        # A reused main canvas can span weeks. Without a native turn marker,
        # keep a recent batch and never promote an old issue into a new turn.
        # Mesh timestamps have second precision. Native turn markers also
        # carry milliseconds; round the lower bound down to match the store.
        cutoff = start - start % 1000 if start and latest <= (head["endedAt"] or now) else latest - 5 * 60_000
        # Approval is durable, even across turns. Carry it separately so the
        # previous review cannot replace a newer controller's activity.
        pending = [c for c in children if c["state"] == "wait" and c["updatedAt"] < cutoff]
        handed_off = {c["handoffFrom"] for c in children if c.get("handoffFrom")
                      and (c["state"] in _LIVE or c["updatedAt"] >= cutoff)}
        children = [c for c in children if c["state"] in _LIVE or
                    c["updatedAt"] >= cutoff or c["id"] in handed_off]
    children.sort(key=lambda c: (c["startedAt"] or c["updatedAt"], c["id"]))
    if children:
        last = max(children, key=lambda c: (c["state"] != "passed", c["updatedAt"]))
        live = {c["state"] for c in children if c["state"] in _LIVE}
        if live:
            state = next(s for s in _LIVE if s in live)
        elif state == "run" and all(c["state"] in ("passed", "done") for c in children):
            state = "merge"
        elif state not in ("run", "stop", "error") or last["updatedAt"] > updated:
            state = last["state"]
        if not live and state not in ("stop", "error") and any(c["state"] == "wait" for c in children):
            state = "wait"
        if not start or (head["endedAt"] and last["updatedAt"] > head["endedAt"]):
            start = min((c["startedAt"] for c in children if c["startedAt"]), default=None)
        if last["updatedAt"] > updated or not head["startedAt"]:
            parent["endedAt"] = last["endedAt"]
            updated = last["updatedAt"]
    # Preserve completed summaries for pinning, not their entire task history.
    if now - updated > 24 * _HOUR and state not in _LIVE:
        children = [c for c in children if c["state"] == "wait"]
    job = _JOBS[state]
    if parent.get("idle"):
        job = "暂无状态记录" if head["tokens"] is not None else "暂无任务记录"
    if state == "run" and children:
        job = "正在协作" if any(c["state"] in _LIVE for c in children) else "主控处理中"
    if state in _LIVE or state == "wait":
        parent["endedAt"] = None
    parent.update(state=state, job=job, startedAt=start, updatedAt=updated, children=children + pending)
    return parent


def snapshot():
    """All conversations (including pin candidates), current workers and recent results."""
    global _cache
    with _LOCK:
        now, seq = time.monotonic(), store.get_change_seq()
        groups = {}
        for folder in _folders(store.get_home() / "sessions"):
            entry = _load(folder, _cache.get(folder), now, seq)
            if entry:
                groups[folder] = entry
        _cache = groups
        now_ms = int(time.time() * 1000)
        rows = []
        aliases = {}
        requests = {}
        for folder, entry in groups.items():
            if store._UUID_RE.fullmatch(folder.name):
                owner = folder.with_name("agy_" + folder.name[:12])
                if owner in groups:
                    aliases.setdefault(owner, []).append(entry)
            for _, bundle in entry.nodes.values():
                for c, _ in bundle:
                    if c.get("_request"):
                        requests.setdefault(c["_request"], []).append(c)
        for folder, entry in groups.items():
            if store._UUID_RE.fullmatch(folder.name) and folder.with_name("agy_" + folder.name[:12]) in aliases:
                continue
            sources = [entry, *aliases.get(folder, [])]
            request = entry.head["_request"]
            start = entry.head["startedAt"]
            if isinstance(request, str) and start and not entry.nodes and len(sources) == 1:
                if any(0 <= start - c["startedAt"] <= 60_000
                       and (not c["endedAt"] or start < c["endedAt"] + 1000)
                       for c in requests.get(request, ())):
                    continue
            nodes = (row for e in sources for _, bundle in e.nodes.values() for row in bundle)
            rows.append(_compose(entry.head, nodes, now_ms))
    rows.sort(key=lambda row: (-row["updatedAt"], row["id"]))
    return {"sessions": rows}

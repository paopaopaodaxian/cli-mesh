"""Small controller replies shared by CLI, Codex and Antigravity MCP clients."""
from __future__ import annotations

import hashlib
import json
import time

from . import brief, history, store

VIEWS = ("compact", "result", "full")
LOCAL = frozenset(("git status --short", "git diff --stat"))


def route(cli, prompt):
    # Never infer executable shell code from a natural-language prompt.
    if not isinstance(prompt, str):
        raise ValueError("prompt 必须是字符串")
    if cli != "auto":
        return cli
    return "shell" if prompt in LOCAL else "deepseek"


def goal_prompt(cli, prompt, steps):
    """Keep dependent steps in one model invocation, never in a shell command."""
    if not isinstance(steps, list) or not steps or not all(
            isinstance(s, str) and s.strip() and "\0" not in s for s in steps):
        raise ValueError("steps 必须是非空字符串组成的非空列表")
    from . import runner
    adapter = route(cli, prompt)
    if adapter == "shell" or not isinstance(runner.load_adapters().get(adapter, {}).get("cmd"), list):
        raise ValueError("steps 只用于模型任务，不能拼入 Shell")
    instructions = "\n".join(f"{i}. {s.strip()}" for i, s in enumerate(steps, 1))
    return f"{prompt}\n同一目标内依次完成以下步骤，统一交付，勿再次派发。\n{instructions}"


def view_of(args, default="compact", *, usage=False):
    view = args.get("view", default)
    if view not in VIEWS and not (usage and view == "usage"):
        raise ValueError("未知 view")
    return view


def receipt(meta, view):
    if view == "full":
        return meta
    item = brief.node(meta, result=view == "result")
    for field in ("session_id", "canvas_id"):
        item[field] = meta[field]
    return item


def runs(args):
    sid, cid, nid = (args[k] for k in ("session_id", "canvas_id", "node_id"))
    run = args.get("run_id")
    if args.get("view") == "delivery":
        versions = history.list_runs(sid, cid, nid)
        for row in versions:
            if (row["current"] if run is None else row["run_id"] == run):
                return {"node_id": nid, "run_id": row["run_id"], "status": row["status"],
                        "delivery": row.get("delivery"), "handoff": row.get("handoff"),
                        "verification": row.get("verification"), "artifact_check": row.get("artifact_check"),
                        **{k: row[k] for k in ("verification_issue", "partial_check", "recheck") if row.get(k)},
                        "verify_exit_code": row.get("verify_exit_code")}
        raise ValueError("未找到该轮交付")
    view = view_of(args)
    if run is None:
        versions = history.list_runs(sid, cid, nid)
        if view != "full":
            versions = [dict(brief.node(r, result=view == "result"), current=r["current"])
                        for r in versions]
        return {"runs": versions}
    tail = args.get("tail")
    if view == "full":
        return history.read_logs(sid, cid, nid, run, tail=tail)
    if tail is None:
        tail = 20
    if type(tail) is not int or not 0 <= tail <= 200:
        raise ValueError("tail 须为 0 到 200，完整日志用 view=full")
    data = history.read_logs(sid, cid, nid, run, tail=tail)
    data.pop("log", None)
    # JSON tools often emit megabytes on one line.
    lines = data["lines"]
    text = "\n".join(lines)
    if len(text) > 4000:
        data.update(lines=text[-4000:].split("\n"), clipped=True)
    return data


def _project(detail, cid, ids, view):
    session = detail["session"]
    if view != "full":
        session = {k: session[k] for k in ("session_id", "initiator") if k in session}
    canvases = []
    for canvas in detail["canvases"]:
        if cid and canvas["canvas_id"] != cid:
            continue
        nodes = canvas["nodes"]
        if ids:
            nodes = [n for n in nodes if n["node_id"] in ids]
            if len(nodes) != len(ids):
                raise ValueError("指定的任务不存在")
        if view == "full":
            canvases.append(dict(canvas, nodes=nodes))
        else:
            canvases.append({"canvas_id": canvas["canvas_id"],
                             "nodes": [brief.node(n, result=view == "result") for n in nodes]})
    if cid and not canvases:
        raise FileNotFoundError(f"画布不存在：{cid}")
    return {"session": session, **({"canvas": canvases[0]} if cid else {"canvases": canvases})}


def _attention(nodes, ids):
    # Only the selected nodes or their ancestors can interrupt a filtered wait.
    by_id = {n["node_id"]: n for n in nodes}
    pending = list(ids or by_id)
    seen = set()
    while pending:
        key = pending.pop()
        if key in seen:
            continue
        seen.add(key)
        node = by_id.get(key, {})
        if node.get("status") == "review":
            return key
        if node.get("status") == "queued":
            pending.extend(node.get("parent_ids") or [])
    return None


def status(args):
    view = view_of(args, usage=True)
    sid, cid = args["session_id"], args.get("canvas_id")
    if cid:
        sid = store.resolve_effective_session_id(sid, cid)
    if not cid and store._UUID_RE.fullmatch(sid) and not store._session_dir(sid).exists():
        matches = [f"{prefix}_{sid[:12]}" for prefix in ("codex", "agy")
                   if store._session_dir(f"{prefix}_{sid[:12]}").exists()]
        if len(matches) == 1:
            sid = matches[0]
    ids = args.get("node_ids", [])
    if not isinstance(ids, list) or not all(isinstance(i, str) and i for i in ids):
        raise ValueError("node_ids 应为任务 ID 列表")
    wait, since = args.get("wait_seconds", 0), args.get("since")
    if type(wait) is not int or not 0 <= wait <= 60:
        raise ValueError("wait_seconds 须为 0 到 60")
    if (ids or wait) and not cid:
        raise ValueError("筛选或等待任务需指定 canvas_id")
    if view == "usage":
        from . import usage
        if ids or wait or since:
            raise ValueError("用量查询不支持筛选节点、等待或增量")
        return usage.report(sid, cid)
    deadline = time.monotonic() + wait
    if wait:
        store.reap_stale_running_nodes()
    while True:
        detail = store.get_session_detail(sid, include_logs=view == "full", canvas_id=cid)
        response = _project(detail, cid, set(ids), view)
        revision = hashlib.sha256(json.dumps(response, sort_keys=True, ensure_ascii=False,
                                               separators=(",", ":")).encode()).hexdigest()[:16]
        remaining = deadline - time.monotonic()
        if wait:
            nodes = response["canvas"]["nodes"]
            active = any(n.get("status") in ("running", "queued") for n in nodes)
            attention = _attention(detail["canvases"][0]["nodes"], ids)
            pending = (revision == since if since else active) and not attention
            if pending and remaining > 0:
                time.sleep(min(remaining, .35))
                continue
            if pending:
                response["timed_out"] = True
            if attention:
                response.update(review_pending=True, review_node_id=attention)
        if since == revision and not response.get("review_pending"):
            response = {"unchanged": True, **({"timed_out": True} if wait else {})}
        response["revision"] = revision
        return response


def wait_for_tasks(args, cancel=None):
    """Collect terminal outcomes together. A pending human decision can interrupt."""
    from . import task_events
    mode = args.get("receipt", "delta")
    if mode not in brief.RECEIPTS:
        raise ValueError("receipt 须为 delta、compact 或 full")
    ids = args.get("node_ids")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i.strip() for i in ids):
        raise ValueError("node_ids 须为本批非空任务 ID 列表")
    ids = list(dict.fromkeys(ids))
    timeout = args.get("timeout_seconds", 540)
    if type(timeout) is not int or not 1 <= timeout <= 7200:
        raise ValueError("timeout_seconds 须为 1 到 7200")
    cid = args["canvas_id"]
    sid = store.resolve_effective_session_id(args["session_id"], cid)
    deadline = time.monotonic() + timeout
    with task_events.subscribe(store._canvas_dir(sid, cid), cancel) as wait:
        while True:
            if cancel and cancel.is_set():
                raise InterruptedError("已取消等待，任务继续执行")
            nodes = {}
            pending = list(reversed(ids))
            while pending:
                nid = pending.pop()
                if nid in nodes:
                    continue
                node = store.get_node(sid, cid, nid)
                if node["status"] in ("queued", "running"):
                    owner = node.get("worker_pid") or node.get("pid")
                    if owner and not store._is_pid_alive(owner):
                        store.reap_stale_running_nodes()
                        node = store.get_node(sid, cid, nid)
                nodes[nid] = node
                if node["status"] == "queued":
                    pending.extend(node.get("parent_ids") or [])
            issues = [i for i, n in nodes.items() if n["status"] in ("failed", "blocked", "review")]
            remaining = deadline - time.monotonic()
            if any(nodes[i]["status"] == "review" for i in issues):
                event = "attention"
            elif all(nodes[i]["status"] in ("done", "failed", "blocked") for i in ids):
                event = "attention" if issues else "completed"
            elif remaining <= 0:
                event = "timeout"
            else:
                wait(min(remaining, 30))  # safety check for a dead worker, no MCP reply
                continue
            selected = dict.fromkeys(ids + issues)
            return {"event": event, "session_id": sid, "canvas_id": cid,
                    **brief.acceptance([nodes[i] for i in selected], ids, event, receipt=mode)}

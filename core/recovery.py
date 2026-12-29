"""Preview and explicitly resubmit a failed attempt and its unstarted dependents."""
from __future__ import annotations

import hashlib
import json

from . import issues, scheduler, store


def _plan(sid, cid, nid, run_id):
    folder = store._canvas_dir(sid, cid) / "nodes"
    nodes = {p.parent.name: store._read_json(p) for p in sorted(folder.glob("*/meta.json"))}
    root = nodes.get(nid, {})
    if (not run_id or root.get("run_id") != run_id or root.get("status") != "failed"
            or issues.resolved(root) or root.get("exit_code") is None or root.get("decision")):
        raise ValueError("只能恢复当前轮尚未解决的执行失败节点，请刷新状态")
    key = (sid, cid, nid)
    state, reason = scheduler._dependencies(key, root["parent_ids"])
    if state != "ready":
        raise ValueError(reason)

    # Expand only through dependency blocks. Never cross completed, rejected,
    # conflict-blocked or independently failed work, even at a fan-in.
    selected = {nid: root}
    candidates = {i: n for i, n in nodes.items() if n.get("status") == "blocked"
                  and n.get("run_id") and not n.get("started_at") and not issues.resolved(n)
                  and (n.get("reason") or "").startswith("上游未通过")}
    while True:
        before = len(selected)
        for i, node in candidates.items():
            parents = node["parent_ids"]
            if i in selected or not any(p in selected for p in parents):
                continue
            others = [p for p in parents if p not in selected]
            if all(p in nodes and nodes[p]["status"] == "done" for p in others):
                if scheduler._dependencies((sid, cid, i), others)[0] == "ready":
                    selected[i] = node
        if len(selected) == before:
            break
    # Old failed chains may already have been replaced by a second set of IDs.
    cutoff = store.parse_iso(root.get("ended_at"))
    outputs = {store._normalize_artifact_path(path, n["cwd"])
               for n in selected.values() for path in n.get("artifacts") or []}
    if outputs:
        for i, n in nodes.items():
            if i in selected or n.get("status") not in ("done", "review"):
                continue
            if store.parse_iso(n.get("started_at")) < cutoff:
                continue
            if any(store._normalize_artifact_path(p, n.get("cwd") or "") in outputs
                   for p in n.get("artifacts") or []):
                raise ValueError(f"后续节点 {i} 已交付同名产物，请先复核，未重跑")
    return selected, nodes


def process(sid, cid, nid, data):
    action = data.get("action")
    if action not in ("preview", "confirm"):
        raise ValueError("请先预览恢复范围")
    sid = store.resolve_effective_session_id(sid, cid)
    scheduler._limit()
    with scheduler._lock():
        selected, nodes = _plan(sid, cid, nid, data.get("run_id"))
        entries, signature = [], []
        for i, node in selected.items():
            spec = scheduler._rerun_spec(node)
            requested = node.get("requested_cli") or node["cli"]
            if i == nid and data.get("idle_timeout") is not None:
                spec["idle_timeout"] = data["idle_timeout"]
            command = scheduler.prepare_spec(spec, requested)
            conflict = scheduler._conflict(spec)
            if conflict:
                raise ValueError(conflict)
            entries.append(dict(node_id=i, label=node["label"], cli=requested,
                                idle_timeout=spec["idle_timeout"]))
            signature.append((sid, cid, i, node["run_id"], spec, command,
                              [nodes[p].get("run_id") for p in node["parent_ids"]]))
        fingerprint = hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()
        if action == "preview":
            return dict(nodes=entries, fingerprint=fingerprint)
        if fingerprint != data.get("fingerprint"):
            raise ValueError("恢复范围或执行参数已变化，请重新预览")
        submitted = []
        for entry in entries:
            i = entry["node_id"]
            try:
                scheduler._enqueue((sid, cid, i), True, idle_timeout=entry["idle_timeout"])
            except (ValueError, OSError) as exc:
                raise ValueError(f"恢复在 {i} 停止，已提交 {submitted}，请刷新核对。{exc}") from exc
            submitted.append(i)
        return dict(session_id=sid, canvas_id=cid, node_ids=submitted, next="wait_for_tasks")

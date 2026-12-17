"""Run-bound human decisions. No approval is inferred from a successful process."""
from __future__ import annotations

from . import checks, store, workspace


def pending():
    items = []
    for path in store._sessions_root().glob("*/canvases/*/nodes/*/meta.json"):
        try:
            node = store._read_json(path)
        except (ValueError, OSError):
            continue
        if node.get("status") == "review":
            items.append({k: node.get(k) for k in (
                "session_id", "canvas_id", "node_id", "run_id", "label", "ended_at",
                "workspace_mode", "verification", "attempt")})
    return sorted(items, key=lambda item: item.get("ended_at") or "")


def preview(sid, cid, nid, run_id):
    key = store.resolve_effective_session_id(sid, cid), cid, nid
    with store._file_lock(store.get_home() / ".schedule.lock"):
        node = store.get_node(*key)
        if not run_id or node.get("run_id") != run_id or node["status"] != "review":
            raise ValueError("待确认轮次已变化，请刷新")
        data = workspace.patch(key, node) if node.get("workspace") else b""
        return dict(diff=data[:160000].decode(errors="replace"), truncated=len(data)>160000,
                    run_id=run_id, target=node["cwd"])


def decide(sid, cid, nid, run_id, action, reason=""):
    if action not in ("approve", "reject") or not isinstance(reason, str) or len(reason) > 1000:
        raise ValueError("请选择批准或驳回，说明限 1000 字")
    reason = reason.strip()
    if action == "reject" and not reason:
        raise ValueError("请填写驳回原因")
    key = store.resolve_effective_session_id(sid, cid), cid, nid
    with store._file_lock(store.get_home() / ".schedule.lock"):
        node = store.get_node(*key)
        if not run_id or node.get("run_id") != run_id or node["status"] != "review":
            raise ValueError("此轮已处理或已过期，请刷新")
        approved = action == "approve"
        applied = False
        if approved:
            for parent, expected in node["input_runs"].items():
                current = store.get_node(key[0], cid, parent)
                if current["status"] != "done" or current.get("run_id") != expected:
                    raise ValueError("上游已变化，请驳回本轮后重新执行")
            if node["workspace_mode"] == "integration":
                if node["verification"] != "passed":
                    raise ValueError("集中复验尚未通过")
                files = node["workspace"]["changed_files"]
                if store.find_running_artifact_conflicts(files, node["cwd"]):
                    raise ValueError("有任务正在修改相同文件，请稍后再确认")
                workspace.apply_verified(key, node)
                applied = True
            elif node["workspace_mode"] == "isolated":
                workspace.patch(key, node)
            elif node["review_hashes"] != checks.snapshot(node["artifacts"], node["cwd"]):
                raise ValueError("待确认产物内容已变化，请驳回后重新执行")
        status = "done" if approved else "failed"
        decision = dict(action=action, run_id=run_id, reason=reason,
                        decided_at=store.utc_now_iso(), applied=applied)
        result = dict(node["handoff"], status=status)
        return store.update_node(*key, status=status, decision=decision, handoff=result,
                                 reason="" if approved else "已驳回：" + reason)

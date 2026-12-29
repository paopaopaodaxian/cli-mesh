"""Display and acknowledge terminal failures separately from execution results."""
from collections import Counter
import hashlib
import json
import uuid

from . import checks, store

ERRORS = ("failed", "blocked")


def resolved(node):
    record = node.get("resolution")
    return node.get("status") in ERRORS and isinstance(record, dict) and record.get("resolved") is True


def order(canvas):
    return (store.parse_iso(canvas.get("updated_at") or canvas.get("created_at")),
            store.parse_iso(canvas.get("created_at")), canvas.get("canvas_id", ""))


def summarize(canvases):
    """Use the most recently updated canvas by default. Live work spans all tabs."""
    totals = Counter()
    rows = {}
    latest = max(canvases, key=order, default={}).get("canvas_id")
    for canvas in canvases:
        counts = Counter("resolved" if resolved(n) else n.get("status", "queued")
                         for n in canvas.get("nodes", []))
        totals.update(counts)
        opened = [n for n in canvas.get("nodes", []) if n.get("status") in ERRORS and not resolved(n)]
        status = next((s for s in ("failed", "blocked", "unknown", "resolved", "done") if counts[s]), "idle")
        row = rows[canvas["canvas_id"]] = dict(status=status, open=len(opened))
        if opened and all(n.get("verification_issue") for n in opened):
            row["issue_label"] = "部分通过" if all(n.get("partial_check") for n in opened) else "验收异常"
    active = next((s for s in ("running", "review", "queued") if totals[s]), None)
    current = rows.get(latest, dict(status="idle", open=0))
    count = totals["failed"] + totals["blocked"]
    return dict(status=active or current["status"], current_canvas_id=latest,
                current_open=current["open"], history_open=count - current["open"],
                resolved_nodes=totals["resolved"], issue_canvases=rows if count or totals["resolved"] else {})


def _revision(node):
    # Imported records may lack a run ID. Bind to their execution fields too.
    keys = ("run_id", "attempt", "status", "reason", "exit_code", "verify_exit_code",
            "created_at", "started_at", "ended_at", "label", "resolution")
    data = json.dumps([node.get(k) for k in keys], sort_keys=True)
    return hashlib.sha256(data.encode()).hexdigest()


def listing(sid):
    detail = store.get_session_detail(sid, include_logs=False)
    items = []
    for canvas in detail["canvases"]:
        for node in canvas["nodes"]:
            if node.get("status") not in ERRORS:
                continue
            items.append(dict(session_id=sid, canvas_id=canvas["canvas_id"],
                              canvas_name=canvas.get("name"), node_id=node["node_id"],
                              label=node.get("label"), cli=node.get("cli"), status=node["status"],
                              reason=node.get("reason"), exit_code=node.get("exit_code"),
                              verify_exit_code=node.get("verify_exit_code"),
                              at=node.get("ended_at") or node.get("updated_at"),
                              attempt=node.get("attempt", 1), resolution=node.get("resolution"),
                              issue_label=("部分通过" if node.get("partial_check") else
                                           "验收异常" if checks.verification_issue(node) else None),
                              revision=_revision(node)))
    items.sort(key=lambda i: store.parse_iso(i["at"]), reverse=True)
    return dict(items=items)


def mark(sid, cid, nid, data):
    action = data.get("action")
    note = data.get("note", "")
    if action not in ("resolve", "reopen") or not isinstance(note, str) or len(note) > 500:
        raise ValueError("请选择解决或重新打开，说明限 500 字")
    owner = store.resolve_effective_session_id(sid, cid)
    path = store._node_dir(owner, cid, nid) / "meta.json"
    if not path.is_file():
        raise FileNotFoundError("找不到该节点")
    with store._file_lock(store.get_home() / ".schedule.lock"), store._file_lock(store._session_dir(owner) / ".lock"):
        node = store._read_json(path)
        if node.get("status") not in ERRORS or data.get("revision") != _revision(node):
            raise ValueError("执行轮次或异常状态已变化，请刷新后再试")
        if resolved(node) == (action == "resolve"):
            raise ValueError("该操作已完成，请刷新")
        record = dict(resolved=action == "resolve", at=store.utc_now_iso(),
                      note=note.strip(), id=uuid.uuid4().hex)
        # Do not touch node/canvas activity timestamps, execution logs or dependencies.
        node["resolution"] = record
        store._atomic_write_json(path, node)
    store.notify_change("issue_changed")
    return record

"""Resolve misplaced shared artifacts against a later, explicitly selected check."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import stat

from . import checks, locate, store, workspace


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _eligible(node, run_id):
    check = node.get("artifact_check") or {}
    if (not run_id or run_id != node.get("run_id") or node["status"] != "failed"
            or node.get("verification") != "failed" or node.get("exit_code") != 0
            or node.get("timed_out") or node.get("verify_exit_code") is not None
            or node.get("workspace_mode") != "shared" or node.get("require_review")
            or node.get("decision") or node.get("recheck") or not check.get("missing")
            or check.get("unchanged") or not node.get("ended_at") or not node.get("started_at")
            or not node.get("reason", "").startswith("产物核验失败")
            or check.get("verified", 0) + len(check["missing"]) != len(node["artifacts"])):
        raise ValueError("仅支持当前轮普通任务中进程成功、仅因缺少产物失败的节点")
    return check["missing"]


def _file(root, name):
    path = root / name
    try:
        if (Path(name).is_absolute() or ".." in Path(name).parts
                or path.resolve(strict=True) != path or not path.is_relative_to(root)):
            return None
        info = path.stat()
        if not stat.S_ISREG(info.st_mode):
            return None
        digest = checks._sha256(str(path))
        after = path.stat()
        if digest and (info.st_ino, info.st_mtime_ns, info.st_size) == (
                after.st_ino, after.st_mtime_ns, after.st_size):
            return [digest, info.st_mtime_ns]
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def _matches(log, root, name):
    # Accept a standalone path or a labelled build result, never a substring.
    paths = (name, "./" + name, str(root / name))
    return any(line.strip() in paths or line.strip().removeprefix("[已生成] ") in paths
               for line in log.splitlines())


def _inspect(key, run_id):
    n = store.get_node(*key)
    missing = _eligible(n, run_id)
    root = Path(n["cwd"]).resolve(strict=True)
    candidates, truncated = locate.find(str(root), missing)
    found = {name: candidates.get(name, []) for name in missing}
    original = [a for a in n["artifacts"] if a not in missing]
    names = set(original).union(*found.values())
    files = {name: _file(root, name) for name in names}
    result = dict(run_id=run_id, candidates=found, truncated=truncated,
                  verify_cmd=n.get("verify_cmd"), evidence=[])
    if any(not files.get(a) for a in original) or not all(found.values()):
        return n, result, files
    # When two runs share a second, use the scheduler's input file to
    # distinguish their start times and exclude pre-existing candidates.
    incoming = workspace.delivery_dir(key, run_id) / "inputs.json"
    start_ns = int(store.parse_iso(n["started_at"]).timestamp()) * 10**9
    if incoming.is_file():
        start_ns = max(start_ns, incoming.stat().st_mtime_ns)
    end = store.parse_iso(n["ended_at"])
    # Store timestamps have second precision. A candidate predating the failed
    # execution, or changed after the evidence run, cannot be certified here.
    for path in store._canvas_dir(*key[:2]).glob("nodes/*/meta.json"):
        try:
            e = store._read_json(path)
            if (e.get("cli") != "shell" or e.get("status") != "done" or e.get("exit_code") != 0
                    or e.get("workspace_mode") != "shared" or e.get("timed_out")
                    or e.get("verification") == "failed" or e.get("recheck") or not e.get("run_id")
                    or not e.get("started_at") or not e.get("ended_at")
                    or store.parse_iso(e["started_at"]) < end or Path(e["cwd"]).resolve() != root):
                continue
            if store.parse_iso(e["started_at"]) == end:
                prior_log = store._node_dir(*key) / "output.log"
                inputs = path.parent / "deliveries" / e["run_id"] / "inputs.json"
                if inputs.stat().st_mtime_ns <= prior_log.stat().st_mtime_ns:
                    continue
            logfile = path.parent / "output.log"
            until = min(int(store.parse_iso(e["ended_at"]).timestamp() + 1) * 10**9,
                        logfile.stat().st_mtime_ns + 1)
            if any(files[a][1] >= until for a in original):
                continue
            log = logfile.read_text(errors="replace")
            checked = set(e.get("artifacts", [])) if (e.get("artifact_check") or {}).get("verified") else set()
            matches = {old: [a for a in paths if a not in original and files[a]
                             and start_ns <= files[a][1] < until
                             and (a in checked or _matches(log, root, a))]
                       for old, paths in found.items()}
            if all(matches.values()):
                proof = dict(node_id=e["node_id"], run_id=e["run_id"], label=e["label"],
                             ended_at=e["ended_at"], paths=matches, command=e["prompt"],
                             verify_cmd=e.get("verify_cmd"), log_sha256=_digest(log))
                proof["fingerprint"] = _digest([key, run_id, n["artifacts"], files, proof])
                result["evidence"].append(proof)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    result["evidence"].sort(key=lambda e: e["ended_at"], reverse=True)
    return n, result, files


def process(sid, cid, nid, data):
    key = store.resolve_effective_session_id(sid, cid), cid, nid
    action = data.get("action", "preview")
    run_id = data.get("run_id")
    if action == "preview":
        return _inspect(key, run_id)[1]
    if action != "confirm":
        raise ValueError("请选择 preview 或 confirm")
    reason = data.get("reason")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 1000:
        raise ValueError("请填写复验依据，限 1000 字")
    with store._file_lock(store.get_home() / ".schedule.lock"):
        n, info, files = _inspect(key, run_id)
        selected = next((e for e in info["evidence"] if e["fingerprint"] == data.get("fingerprint")), None)
        if not selected:
            raise ValueError("复验记录或产物已变化，请重新核对")
        paths = data.get("paths")
        if (not isinstance(paths, dict) or paths.keys() != selected["paths"].keys()
                or any(val not in selected["paths"][old] for old, val in paths.items())):
            raise ValueError("请为所有缺失项明确选择复验覆盖的路径")
        actual = [paths.get(a, a) for a in n["artifacts"]]
        if len(set(actual)) != len(actual):
            raise ValueError("多个声明不能共用一份文件")
        for parent, expected in n.get("input_runs", {}).items():
            upstream = store.get_node(*key[:2], parent)
            if upstream.get("run_id") != expected or upstream["status"] != "done":
                raise ValueError("上游轮次或状态已变化")
        if store.find_running_artifact_conflicts(actual, n["cwd"]):
            raise ValueError("产物正在被其他任务修改")
        root = Path(n["cwd"]).resolve(strict=True)
        if any(_file(root, a) != files[a] for a in actual):
            raise ValueError("文件已变化，请重新核对")
        original = {k: n.get(k) for k in ("status", "verification", "reason", "artifact_check",
                                           "artifacts", "handoff", "ended_at", "verify_exit_code")}
        record = dict(original=original, run_id=run_id, evidence=selected, paths=paths,
                      hashes={a: files[a][0] for a in actual}, reason=reason.strip(),
                      confirmed_at=store.utc_now_iso())
        handoff = dict(n.get("handoff") or {}, status="done", verification="rechecked",
                       changed_files=actual)
        if handoff.get("summary") == (n["label"] + " · 失败")[:600]:
            handoff["summary"] = ("已复验通过 · " + reason.strip())[:600]
        store.update_node(*key, status="done", reason="", verification="rechecked",
                          artifacts=actual, artifact_check=dict(checked=len(actual), verified=len(actual),
                                                               missing=[], unchanged=[]),
                          recheck=record, handoff=handoff)
        return dict(status="done", verification="rechecked", run_id=run_id, paths=paths,
                    evidence_node=selected["node_id"], evidence_run=selected["run_id"])

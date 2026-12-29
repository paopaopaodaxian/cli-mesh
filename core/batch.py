"""Preflight an entire DAG and submit independent tasks without waiting for execution."""
from __future__ import annotations

import hashlib
import json
import os
from graphlib import TopologicalSorter, CycleError

from . import control, runner, scheduler, store

_DEFAULTS = dict(cli="auto", cwd=None, parent_ids=[], artifacts=[], verify_cmd=None,
                 idle_timeout=None, max_retries=0, workspace_mode="shared",
                 allow_overlap=False, require_review=False, deepseek_lane=None,
                 deepseek_fresh=False, kimi_lane=None, kimi_fresh=False)
_TASK_KEYS = set(_DEFAULTS) | {"node_id", "label", "prompt", "steps", "task_type", "risk_level"}


def _string(obj, name):
    value = obj.get(name)
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError(f"{name} 必须是非空字符串")
    return value


def _draft(task, args):
    if not isinstance(task, dict) or task.keys() - _TASK_KEYS:
        raise ValueError("任务必须为对象且仅含批量派发支持的参数")
    nid = store._safe_id(_string(task, "node_id"))
    spec = dict(_DEFAULTS, cli=args.get("cli", "auto"), cwd=args.get("cwd", os.getcwd()))
    spec.update(task)
    del spec["node_id"]
    for key in ("cli", "prompt", "label", "cwd"):
        _string(spec, key)
    spec["cwd"] = os.path.abspath(os.path.expanduser(spec["cwd"]))
    if "verify_cmd" in task:
        _string(task, "verify_cmd")
    for key in ("artifacts", "parent_ids"):
        values = spec[key]
        if not isinstance(values, list) or not all(
                isinstance(v, str) and v.strip() and "\0" not in v for v in values):
            raise ValueError(f"{key} 应为非空字符串列表")
    for pid in spec["parent_ids"]:
        store._safe_id(pid)
    if "steps" in spec:
        spec["prompt"] = control.goal_prompt(spec["cli"], spec["prompt"], spec.pop("steps"))
    context = args.get("shared_context", "")
    adapter = control.route(spec["cli"], spec["prompt"])
    if context and adapter != "shell":
        # String templates execute via a shell. Never splice model context into one.
        _, shell, _, _ = runner.build_command(adapter, spec["prompt"], spec["cwd"])
        if not shell:
            spec["prompt"] = f"共同背景\n{context}\n\n本项任务\n{spec['prompt']}"
    digest = hashlib.sha256(json.dumps(spec, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return nid, dict(spec, layer=None, timeout=None, batch_fingerprint=digest)


def _plan(sid, cid, drafts):
    reused = set()
    graph = {}
    for nid, spec in drafts.items():
        try:
            existing = store.get_node(sid, cid, nid)
        except FileNotFoundError:
            scheduler.prepare_spec(spec.copy(), spec["cli"])
        else:
            if existing.get("batch_fingerprint") != spec["batch_fingerprint"]:
                raise ValueError(f"{nid} 已存在且任务参数不同，请使用新 ID")
            reused.add(nid)
        graph[nid] = []
        for pid in spec["parent_ids"]:
            if pid in drafts:
                graph[nid].append(pid)
            else:
                try:
                    store.get_node(sid, cid, pid)
                except FileNotFoundError:
                    raise ValueError(f"{nid} 缺少上游节点 {pid}") from None
    try:
        order = list(TopologicalSorter(graph).static_order())
    except CycleError as exc:
        raise ValueError("任务存在循环依赖 " + " → ".join(exc.args[1])) from None

    ancestors, writers = {}, {}
    for nid in order:
        spec = drafts[nid]
        ancestors[nid] = set(graph[nid])
        for pid in graph[nid]:
            ancestors[nid].update(ancestors[pid])
        if spec["workspace_mode"] != "shared":
            continue
        for name in spec["artifacts"]:
            path = store._normalize_artifact_path(name, spec["cwd"])
            prior = writers.get(path)
            if prior and prior != nid and prior not in ancestors[nid]:
                raise ValueError(f"{prior} 与 {nid} 产物冲突，请拆分路径或声明依赖")
            writers[path] = nid
    return order, reused


def dispatch(args):
    if not isinstance(args, dict) or args.keys() - {
            "session_id", "canvas_id", "tasks", "cwd", "cli", "shared_context"}:
        raise ValueError("批次参数无效")
    cid = store._safe_id(_string(args, "canvas_id"))
    sid = store.resolve_effective_session_id(store._safe_id(_string(args, "session_id")), cid)
    folder = store._canvas_dir(sid, cid)
    if not (folder / "canvas.json").is_file():
        raise ValueError(f"画布不存在 {sid}/{cid}")
    if not isinstance(args.get("tasks"), list) or not args["tasks"]:
        raise ValueError("tasks 必须是非空数组")
    context = args.get("shared_context", "")
    if not isinstance(context, str) or "\0" in context:
        raise ValueError("shared_context 必须为字符串")
    for key in ("cli", "cwd"):
        if key in args:
            _string(args, key)
    drafts = {}
    for task in args["tasks"]:
        nid, spec = _draft(task, args)
        if nid in drafts:
            raise ValueError(f"重复的 node_id {nid}")
        drafts[nid] = spec

    submitted, errors = [], []
    # Serialize concurrent retries of a canvas, never hold this lock during execution.
    with store._file_lock(folder / ".batch.lock"):
        order, reused = _plan(sid, cid, drafts)
        for nid in order:
            if nid in reused:
                continue
            spec = drafts[nid]
            try:
                scheduler.submit(sid, cid, nid, background=True, on_log=None, spec=spec)
            except Exception as exc:
                errors.append({"node_id": nid, "reason": str(exc)[:240]})
                # A failed worker launch leaves a terminal node that must be reviewed.
                try:
                    node = store.get_node(sid, cid, nid)
                except FileNotFoundError:
                    continue
                if node.get("batch_fingerprint") != spec["batch_fingerprint"]:
                    continue
            submitted.append(nid)
    accepted = reused.union(submitted)
    return dict(session_id=sid, canvas_id=cid, ok=not errors, errors=errors,
                node_ids=[i for i in order if i in accepted], submitted=submitted,
                reused=[i for i in order if i in reused])

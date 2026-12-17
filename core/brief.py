RECEIPTS = ("delta", "compact", "full")


def _present(value):
    if isinstance(value, str):
        return bool(value.strip())
    return value is not None and value not in ([], {}, ())


def _text(value, limit):
    text = str(value).strip()
    return text[:limit], len(text) > limit


def node(meta, *, result=False):
    meta = meta if isinstance(meta, dict) else {}
    out, truncated = {}, False
    fields = ("node_id", "run_id", "label", "cli", "status", "verification",
              "attempt", "exit_code", "reason", "parent_ids", "fallback_from", "fallback_reason")
    for key in fields:
        value = meta.get(key)
        if isinstance(value, str):
            value = value.strip()
        if not _present(value):
            continue
        if key in ("label", "reason"):
            value, cut = _text(value, 60 if key == "label" else 180)
            truncated |= cut
        if _present(value):
            out[key] = value
    if meta.get("status") == "review":
        out["workspace_mode"] = meta.get("workspace_mode") or "unknown"
    for field in ("kimi_session", "deepseek_session"):
        session = meta.get(field)
        if session:
            out[field] = {k: session[k] for k in ("lane", "mode", "turn")}
    if meta.get("recheck"):
        out["evidence_node"] = meta["recheck"]["evidence"]["node_id"]
    if result:
        check = meta.get("artifact_check") or {}
        if check.get("missing"):
            out["missing"] = check["missing"][:5]
            if check.get("candidates"):
                out["candidates"] = {k: check["candidates"].get(k, [])[:3] for k in out["missing"]}
        handoff = meta.get("handoff")
        handoff = handoff if isinstance(handoff, dict) else {}
        if meta.get("cli") == "shell" and handoff.get("shell_preview"):
            out["shell_preview"] = handoff["shell_preview"]
        if handoff.get("changes"):
            out["changes"], cut = _text(handoff["changes"], 180)
            truncated |= cut
        if handoff.get("requirement_ids"):
            out["requirement_ids"] = handoff["requirement_ids"][:32]
        truncated |= bool(handoff.get("truncated"))
        test = handoff.get("self_test")
        if isinstance(test, dict) and test.get("status") in ("passed", "failed", "skipped", "invalid", "missing"):
            detail, cut = _text(test.get("detail") or "", 160)
            out["self_test"] = {"status": test["status"], "detail": detail}
            truncated |= cut
        if _present(handoff.get("summary")):
            summary, cut = _text(handoff["summary"], 180)
            truncated |= cut
            if summary:
                out["summary"] = summary
        for key, count, width in (("changed_files", 6, 120),
                                  ("open_risks", 3, 100)):
            value = handoff.get(key, [])
            values = value if isinstance(value, (list, tuple)) else [value]
            items = []
            for item in values[:count]:
                if not _present(item):
                    continue
                text, cut = _text(item, width)
                truncated |= cut
                if text:
                    items.append(text)
            if items:
                out[key] = items
            truncated |= len(values) > count
    if truncated:
        out["truncated"] = True
    return out


def _needs_detail(item, meta, needs_review):
    return (needs_review or item.get("fallback_from") or item.get("fallback_reason")
            or item.get("attempt", 1) != 1 or item.get("evidence_node")
            or item.get("missing") or meta.get("decision"))


def _compact_node(item, meta, is_parent, needs_review):
    """Project the same sanitized evidence used for full receipts."""
    if not item.get("changed_files") and meta.get("artifacts"):
        paths = meta["artifacts"]
        item["artifacts"] = [path[:120] for path in paths[:6]]
        if len(paths) > 6 or any(len(path) > 120 for path in paths[:6]):
            item["truncated"] = True
    if _needs_detail(item, meta, needs_review):
        if item.get("fallback_reason"):
            item["fallback_reason"], cut = _text(item["fallback_reason"], 180)
            if cut:
                item["truncated"] = True
        return item
    keep = {"node_id", "status", "changed_files", "artifacts", "truncated", "shell_preview"}
    if is_parent:
        for key in ("changed_files", "artifacts"):
            if len(item.get(key, [])) > 3:
                item[key] = item[key][:3]
                item["truncated"] = True
    else:
        keep.update(("summary", "verification", "self_test"))
        if "summary" in item:
            item["summary"], cut = _text(item["summary"], 100)
            if cut:
                item["truncated"] = True
    return {k: v for k, v in item.items() if k in keep}


def _delta_node(item, meta, needs_review):
    """One final-attempt delta per goal, with details kept on exceptional runs."""
    if (item.get("changes") or item.get("shell_preview")) and not item.get("open_risks") and item.get("status") == "done":
        item.pop("summary", None)
    if item.get("shell_preview") and item["status"] == "done" and not item.get("open_risks"):
        # Standalone searches have no independent verifier. Keep that fact in focus.
        needs_review = item.get("verification") not in ("passed", "not_requested")
    if _needs_detail(item, meta, needs_review):
        return _compact_node(item, meta, False, True)
    keep = {"node_id", "status", "changed_files", "changes", "requirement_ids",
            "verification", "self_test", "truncated", "shell_preview", "summary"}
    if "self_test" in item:
        item["self_test"] = {"status": item["self_test"]["status"]}
    return {k: v for k, v in item.items() if k in keep}


def acceptance(selected, requested, event, receipt="compact"):
    """Summarize final attempts only. A worker's claim never sets Mesh verification."""
    if receipt not in RECEIPTS:
        raise ValueError("receipt 须为 delta、compact 或 full")
    from collections import Counter
    selected = list(selected)
    parents = {pid for meta in selected for pid in meta.get("parent_ids") or []}
    states, tests, checks = Counter(), Counter(), Counter()
    artifacts = {"declared": 0, "checked": 0, "verified": 0}
    commands = Counter()
    focus = []
    items = []
    for meta in selected:
        item = node(meta, result=True)
        status = meta.get("status")
        verification = meta.get("verification") or "unknown"
        states[status] += 1
        checks[verification] += 1
        check = meta.get("artifact_check") or {}
        artifacts["declared"] += len(meta.get("artifacts") or [])
        for k in ("checked", "verified"):
            artifacts[k] += check.get(k, 0)
        if meta.get("verify_cmd"):
            code = meta.get("verify_exit_code")
            if code is None:
                commands["not_run"] += 1
            else:
                commands["passed" if code == 0 else "failed"] += 1
                item["verify_exit_code"] = code
        reasons = []
        if status != "done":
            reasons.append(status)
        if meta.get("cli") in ("deepseek", "kimi") and status in ("done", "review", "failed"):
            test = item.setdefault("self_test", {"status": "missing"})
            tests[test["status"]] += 1
            if test["status"] != "passed":
                reasons.append("self_test_" + test["status"])
        if status == "done" and verification not in ("passed", "rechecked"):
            reasons.append("artifacts_only" if verification == "artifacts_checked" else "unverified")
        if item.get("open_risks"):
            reasons.append("open_risks")
        if reasons:
            focus.append({"node_id": meta["node_id"], "reasons": reasons})
        if receipt == "delta":
            item = _delta_node(item, meta, bool(reasons))
        elif receipt == "compact":
            item = _compact_node(item, meta, meta["node_id"] in parents, bool(reasons))
        items.append(item)
    return {"acceptance": {"requested": len(requested), "status": dict(states),
                           "self_test": dict(tests), "verification": dict(checks),
                           "artifacts": artifacts, "commands": dict(commands), "focus": focus,
                           "next": {"completed": "final_review", "timeout": "resume_wait",
                                    "attention": "resolve_issues"}[event]},
            "nodes": items}

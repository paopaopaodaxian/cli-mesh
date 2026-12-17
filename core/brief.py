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
    session = meta.get("kimi_session")
    if session:
        out["kimi_session"] = {k: session[k] for k in ("lane", "mode", "turn")}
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

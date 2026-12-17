"""Pure aggregation of token usage across task runs."""


def _model_totals(model):
    return {"model": model, "actual_tokens": 0, "estimated_tokens": 0,
            "runs": 0, "unmeasured": 0, "cached_tokens": 0}


def _task_totals(meta):
    return {"canvas_id": meta.get("canvas_id"), "label": meta.get("label"),
            "node_id": meta.get("node_id"), "cli": meta.get("cli"), "model": None,
            "runs": 0, "actual_tokens": 0, "estimated_tokens": 0,
            "unmeasured": 0, "cached_tokens": 0}


def _add(target, usage):
    target["runs"] += 1
    if usage is None:
        target["unmeasured"] += 1
        return
    source = "actual_tokens" if usage.get("source") == "actual" else "estimated_tokens"
    target[source] += usage.get("total_tokens", 0)
    target["cached_tokens"] += usage.get("cached_tokens", 0)


def aggregate(controller, runs):
    """Return usage totals without retaining or exposing run metadata."""
    result = {"controller": controller, "runs": 0, "actual_tokens": 0,
              "estimated_tokens": 0, "unmeasured": 0, "cached_tokens": 0,
              "models": [], "tasks": []}
    models, tasks, task_models = {}, {}, {}
    seen = set()
    for meta in runs:
        cli = meta.get("cli")
        node_id = meta.get("node_id")
        if str(cli or "").strip().lower() == "shell":
            continue
        if node_id == "root" and not meta.get("run_id"):
            continue
        canvas_id = meta.get("canvas_id")
        attempt = meta.get("attempt")
        identity = (canvas_id, node_id, meta.get("run_id") or attempt)
        if identity in seen:
            continue
        seen.add(identity)
        usage = meta.get("usage")
        model = (usage or {}).get("model") or str(cli or "未知")
        task_key = (canvas_id, node_id)
        if task_key not in tasks:
            tasks[task_key] = _task_totals(meta)
            task_models[task_key] = set()
        if model is not None:
            task_models[task_key].add(model)
        if model not in models:
            models[model] = _model_totals(model)
        for target in (result, models[model], tasks[task_key]):
            _add(target, usage)
    for key, task in tasks.items():
        names = sorted(task_models[key])
        task["model"] = ", ".join(names) if names else None
    result["models"] = list(models.values())
    result["tasks"] = list(tasks.values())
    return result

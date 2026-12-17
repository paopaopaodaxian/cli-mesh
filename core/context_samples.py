from collections import deque


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _timestamp(record, key):
    value = record.get(key, "")
    return value if isinstance(value, str) else ""


def _sample(model, input_tokens, output_tokens, limit, at):
    return {
        "model": model,
        "used": input_tokens + output_tokens,
        "input": input_tokens,
        "output": output_tokens,
        "limit": limit,
        "at": at,
    }


def _antigravity(records):
    samples = deque(maxlen=5)
    for record in records:
        if not isinstance(record, dict) or record.get("type") != "PLANNER_RESPONSE":
            continue
        input_tokens = _count(record.get("input_tokens"))
        cache_tokens = _count(record.get("cache_read_tokens", 0))
        output_tokens = _count(record.get("output_tokens"))
        if input_tokens is None or cache_tokens is None or output_tokens is None:
            continue
        input_tokens += cache_tokens
        if input_tokens == 0:
            continue
        model = record.get("model")
        if not isinstance(model, str):
            model = ""
        if samples and samples[-1]["model"] != model:
            samples.clear()
        samples.append(_sample(
            model, input_tokens, output_tokens, None, _timestamp(record, "created_at")
        ))
    return list(samples)


def _codex(records):
    samples = deque(maxlen=5)
    model = ""
    previous_snapshot = None
    for record in records:
        if not isinstance(record, dict):
            continue
        payload = record.get("payload")
        if not isinstance(payload, dict):
            continue
        if record.get("type") == "turn_context":
            new_model = payload.get("model")
            if not isinstance(new_model, str):
                new_model = ""
            if new_model != model:
                samples.clear()
            model = new_model
            previous_snapshot = None
            continue
        if record.get("type") != "event_msg" or payload.get("type") != "token_count":
            continue
        info = payload.get("info")
        usage = info.get("last_token_usage") if isinstance(info, dict) else None
        if not isinstance(usage, dict):
            continue
        input_tokens = _count(usage.get("input_tokens"))
        output_tokens = _count(usage.get("output_tokens"))
        if not input_tokens or output_tokens is None:
            continue
        snapshot = (usage, info.get("total_token_usage"))
        if snapshot == previous_snapshot:
            continue
        previous_snapshot = snapshot
        limit = _count(info.get("model_context_window")) or None
        samples.append(_sample(
            model, input_tokens, output_tokens, limit, _timestamp(record, "timestamp")
        ))
    return list(samples)


def collect(controller, records) -> list[dict]:
    if controller == "Codex":
        return _codex(records)
    if controller == "Antigravity":
        return _antigravity(records)
    return []

"""Bounded, JSON-safe packets for downstream AI prompts."""

import json

_STAGES = (
    (150, 6, 120, 2, 90),
    (60, 2, 60, 1, 60),
    (0, 0, 0, 0, 0),
    (0, 0, 0, 0, 0),
)


def _size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _item(source, spec, details):
    summary_size, file_count, file_size, risk_count, risk_size = spec
    keys = ("node_id", "run_id", "status", "verification") if details else ("node_id", "run_id")
    empty = (None, "", [], {})
    item = {key: source[key] for key in keys if source.get(key) not in empty}
    cut = not details and any(source.get(key) not in empty for key in ("status", "verification"))
    summary = str(source.get("summary") or "")
    if summary and summary_size:
        item["summary"] = summary[:summary_size]
    cut = cut or len(summary) > summary_size
    for key, count, width in (
        ("changed_files", file_count, file_size),
        ("open_risks", risk_count, risk_size),
    ):
        values = [str(value) for value in (source.get(key) or []) if value]
        selected = values[:count]
        if selected:
            item[key] = [value[:width] for value in selected]
        cut = cut or len(values) > count or any(len(value) > width for value in selected)
    if cut:
        item["truncated"] = True
    return item


def build(inputs, limit=4096):
    for index, spec in enumerate(_STAGES):
        items = [_item(source, spec, index < 3) for source in inputs]
        if index == 3 or _size(items) <= limit:
            return items

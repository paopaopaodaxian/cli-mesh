"""Small, JSON-safe handoffs for downstream nodes."""

import json
import os
import stat
from pathlib import Path

_REPORT_LIMIT = 64 * 1024
_COMPACT_LIMIT = 24 * 1024


def _fallback_summary(meta, result):
    label = meta.get("label") or meta.get("node_id") or "task"
    status = result.get("status") or meta.get("status")
    outcome = {"review": "已执行", "done": "已完成", "failed": "失败", "blocked":"已阻塞"}.get(status, "未记录结果")
    if not isinstance(outcome, str):
        outcome = json.dumps(outcome, ensure_ascii=False, default=str)
    return f"{label} · {outcome}"[:600]


def read_report(report_path):
    if report_path is None:
        return None, []
    path = Path(report_path)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None, []
    except OSError:
        return None, ["报告无法读取，已忽略"]
    if stat.S_ISLNK(info.st_mode):
        return None, ["报告是符号链接，已忽略"]
    if not stat.S_ISREG(info.st_mode):
        return None, ["报告不是普通文件，已忽略"]
    if info.st_size > _REPORT_LIMIT:
        return None, ["报告超过 64 KB，已忽略"]

    fd = None
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path, flags)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None, ["报告不是普通文件，已忽略"]
        if info.st_size > _REPORT_LIMIT:
            return None, ["报告超过 64 KB，已忽略"]
        with os.fdopen(fd, "rb") as stream:
            fd = None
            raw = stream.read(_REPORT_LIMIT + 1)
        if len(raw) > _REPORT_LIMIT:
            return None, ["报告超过 64 KB，已忽略"]
        return parse_report(raw)
    except OSError:
        return None, ["报告无法读取，已忽略"]
    finally:
        if fd is not None:
            os.close(fd)


def parse_report(raw):
    if len(raw) > _REPORT_LIMIT:
        return None, ["报告超过 64 KB，已忽略"]
    try:
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError
        if "summary" in data and not isinstance(data["summary"], str):
            raise ValueError
        risks = data.get("open_risks", [])
        if not isinstance(risks, list) or not all(isinstance(risk, str) for risk in risks):
            raise ValueError
        for text in [data.get("summary", ""), *risks]:
            text.encode("utf-8")
        return data, risks
    except (OSError, UnicodeError, ValueError, TypeError, RecursionError):
        return None, ["报告格式错误，已忽略"]


def final_report(text, path):
    """Only parse the final DSH answer. Tool output is not a report."""
    prefix = "CLI_MESH_REPORT "
    answer = text.strip()
    for line in reversed(answer.splitlines()):
        if line.strip().startswith(prefix):
            raw = line.strip()[len(prefix):].encode("utf-8", "replace")
            return parse_report(raw)
    return read_report(path)


def self_test(report):
    """Only accept an executor claim, never a command or a Mesh verdict."""
    data, warnings = report
    if data is None or "self_test" not in data:
        if data is None and warnings:
            return dict(status="invalid", detail=warnings[0])
        return dict(status="missing", detail="未收到自测记录")
    item = data["self_test"]
    if isinstance(item, dict):
        status = item.get("status")
        detail = item.get("detail")
        if status in ("passed", "failed", "skipped") and isinstance(detail, str):
            detail = detail.encode("utf-8", "replace").decode().strip()
            if detail:
                return dict(status=status, detail=detail[:240])
        if status == "failed":
            return dict(status="failed", detail="执行方报告失败，未说明原因")
    return dict(status="invalid", detail="自测记录格式错误")


def delta_fields(data):
    """Only the reporting worker can supply business changes, never verification."""
    fields = {}
    changes = data.get("changes")
    if isinstance(changes, str) and changes.strip():
        text = changes.strip().encode("utf-8", "replace").decode()
        fields["changes"] = text[:360]
        if len(text) > 360:
            fields["truncated"] = True
    ids = data.get("requirement_ids")
    if isinstance(ids, list):
        unique = dict.fromkeys(x.strip() for x in ids if isinstance(x, str)
                               and 0 < len(x.strip()) <= 64 and x.strip().isprintable()
                               and not any(c.isspace() for c in x.strip()))
        if unique:
            fields["requirement_ids"] = list(unique)[:32]
        if len(unique) > 32:
            fields["truncated"] = True
    return fields


def build(meta, result, report_path, changed_files, *, report=None):
    data, risks = report if report is not None else read_report(report_path)
    report_summary = (data or {}).get("summary")
    return {
        **delta_fields(data or {}),
        **({"self_test": self_test((data, risks))} if meta.get("task_type") != "discussion" and (meta.get("cli") in ("deepseek", "kimi") or (meta.get("task_type") and meta.get("cli") != "shell")) else {}),
        "schema_version": 1,
        "node_id": meta.get("node_id"),
        "run_id": meta.get("run_id"),
        "label": meta.get("label"),
        "summary": (report_summary or _fallback_summary(meta, result))[:600],
        "changed_files": [str(path) for path in changed_files],
        "open_risks": [risk[:160] for risk in risks[:5]],
        "status": result.get("status"),
        "verification": result.get("verification"),
        "exit_code": result.get("exit_code"),
        "verify_exit_code": result.get("verify_exit_code"),
    }


def _size(value):
    return len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))


def compact(parents):
    items = []
    for parent in parents:
        handoff = parent.get("handoff")
        handoff = handoff if isinstance(handoff, dict) else {}
        result = parent.get("result")
        result = result if isinstance(result, dict) else {}

        def get(key, default=None):
            for source in (handoff, parent, result):
                value = source.get(key)
                if value is not None:
                    return value
            return default

        items.append({
            "schema_version": get("schema_version", 1),
            "node_id": get("node_id"),
            "run_id": get("run_id"),
            "label": get("label"),
            "summary": str(get("summary") or _fallback_summary(parent, result))[:600],
            "changed_files": [str(path) for path in (get("changed_files", []) or [])],
            "open_risks": [str(risk)[:160] for risk in (get("open_risks", []) or [])[:5]],
            "status": get("status"),
            "verification": get("verification"),
            "exit_code": get("exit_code"),
            "verify_exit_code": get("verify_exit_code"),
        })

    if _size(items) > _COMPACT_LIMIT:
        for item in items:
            if len(item["summary"]) > 160:
                item["summary"] = item["summary"][:160] + " [已截短]"
            item["open_risks"] = [risk[:80] for risk in item["open_risks"][:2]]

    if _size(items) > _COMPACT_LIMIT:
        for item in items:
            item["summary"] = "[已截短]"
            if item["open_risks"] or item["changed_files"]:
                item["open_risks"] = ["[已截短]"]
            item["changed_files"] = []
            if item["verification"] is not None:
                item["verification"] = "[已截短]"
            if isinstance(item["label"], str) and len(item["label"]) > 80:
                item["label"] = item["label"][:80] + " [已截短]"

    if _size(items) > _COMPACT_LIMIT:
        items = [{
            "node_id": item["node_id"],
            "run_id": item["run_id"],
            "summary": "[已截短]",
            "status": item["status"],
        } for item in items]
    if _size(items) > _COMPACT_LIMIT:
        raise ValueError("上游标识总计超过 24 KB，请分组提交")
    return items

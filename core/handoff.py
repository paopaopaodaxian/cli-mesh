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


def _read_report(report_path):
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
        return data.get("summary") or None, risks
    except (OSError, UnicodeError, ValueError, TypeError, RecursionError):
        return None, ["报告格式错误，已忽略"]
    finally:
        if fd is not None:
            os.close(fd)


def build(meta, result, report_path, changed_files):
    report_summary, risks = _read_report(report_path)
    return {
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

"""Parse `codex exec --json` events without logging private payloads.

Only final assistant messages and bounded, sanitized status labels are exposed
to the log.  Reasoning, commentary, commands and tool payloads never leave the
stream object.
"""
from __future__ import annotations

import json
import re

_ANSI = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\)|[ -/]*[0-~])"
)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_DISPLAY_LIMIT = 4000
_DIAG_LIMIT = 200
_RECONNECT = re.compile(r"^Reconnecting(?:\.\.\.|…)\s+\d+/\d+(?:\s|$)", re.I)
_FINAL_PHASES = {"", "final", "answer", "final_answer"}
_EXCLUDED_PHASES = {"commentary", "partial_answer"}

_ITEM_LABELS = {
    "command_execution": "[Codex] 执行命令",
    "file_change": "[Codex] 修改文件",
    "mcp_tool_call": "[Codex] 调用工具",
    "dynamic_tool_call": "[Codex] 调用工具",
    "tool_call": "[Codex] 调用工具",
    "function_call": "[Codex] 调用工具",
    "web_search": "[Codex] 网络搜索",
    "todo_list": "[Codex] 更新计划",
    "tool_search": "[Codex] 查找工具",
    "sub_agent_activity": "[Codex] 子代理活动",
    "hook_prompt": "[Codex] 钩子提示",
}


def _count(value):
    return type(value) is int and value >= 0


def _safe_display(text, limit=_DISPLAY_LIMIT):
    if not isinstance(text, str):
        return None
    text = _ANSI.sub("", text)
    text = _CONTROL.sub("", text)
    if len(text) > limit:
        text = text[:limit] + "…"
    return text


def _brief(value, limit=_DIAG_LIMIT):
    if not isinstance(value, str):
        return ""
    text = _ANSI.sub("", value)
    text = " ".join(_CONTROL.sub("", text).split())
    if len(text) > limit:
        text = text[:limit] + "…"
    return text


def _error_detail(value):
    if isinstance(value, str):
        return _brief(value)
    if isinstance(value, dict):
        for key in ("message", "error", "reason", "detail"):
            item = value.get(key)
            if isinstance(item, str) and item.strip():
                return _brief(item)
            if isinstance(item, dict):
                nested = _error_detail(item)
                if nested:
                    return nested
    return ""


def _agent_text(item):
    text = item.get("text")
    if isinstance(text, str):
        return text
    content = item.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and part.get("type") in (None, "text", "output_text"):
                value = part.get("text")
                if isinstance(value, str):
                    parts.append(value)
        if parts:
            return "\n".join(parts)
    return None


def _is_final_message(item):
    phase = item.get("phase")
    if phase is None:
        return True
    if not isinstance(phase, str):
        return False
    phase = phase.strip().lower()
    if phase in _EXCLUDED_PHASES:
        return False
    return phase in _FINAL_PHASES


def _actual_usage(raw):
    if not isinstance(raw, dict):
        return None
    inp = raw.get("input_tokens")
    out = raw.get("output_tokens")
    cached_raw = raw.get("cached_input_tokens", raw.get("cached_tokens", 0))
    if not (_count(inp) and _count(out) and _count(cached_raw)):
        return None
    if inp + out <= 0 or cached_raw > inp:
        return None
    # Codex input_tokens already includes cached_input_tokens; never add them
    # again.  Mesh's standard actual shape reports total as input + output.
    return {
        "model": "codex",
        "source": "actual",
        "input_tokens": inp,
        "cached_tokens": cached_raw,
        "output_tokens": out,
        "total_tokens": inp + out,
    }


class Stream:
    def __init__(self):
        self.text = ""
        self.error = ""
        self.usage = None
        self._completed = False
        self._usage = None
        self._failure = ""
        self._retry = ""
        self._answer_after_retry = False
        self.reconnects = 0

    def _set_failure(self, message):
        if not self._failure:
            self._failure = message
            self.error = message

    def _handle_item(self, item):
        if not isinstance(item, dict):
            return None
        kind = item.get("type")
        if not isinstance(kind, str):
            return None
        if kind == "reasoning":
            return None
        if kind == "agent_message":
            if not _is_final_message(item):
                return None
            text = _agent_text(item)
            if text is None:
                return None
            self.text = text
            self._answer_after_retry = bool(text.strip())
            return _safe_display(text)
        if kind == "error":
            detail = _error_detail(item)
            message = "Codex 错误" + (f": {detail}" if detail else "")
            self._set_failure(message)
            return None
        return _ITEM_LABELS.get(kind)

    def feed(self, line: str):
        if isinstance(line, bytes):
            line = line.decode("utf-8", "replace")
        if not isinstance(line, str):
            return None
        raw = line.strip()
        if not raw:
            return None
        try:
            event = json.loads(raw)
        except (ValueError, TypeError, RecursionError):
            return None
        if not isinstance(event, dict):
            return None
        typ = event.get("type")
        if not isinstance(typ, str):
            return None

        if typ in ("item.started", "item.updated"):
            return None
        if typ == "item.completed":
            return self._handle_item(event.get("item"))
        if typ == "turn.completed":
            # A transport retry is provisional until a new answer AND completion.
            if self._answer_after_retry:
                self._retry = ""
            self._completed = True
            self._usage = _actual_usage(event.get("usage"))
            return None
        if typ == "turn.failed":
            detail = _error_detail(event.get("error")) or _error_detail(event.get("message"))
            self._set_failure("Codex 未正常完成" + (f": {detail}" if detail else ""))
            return None
        if typ == "error":
            detail = _error_detail(event.get("message")) or _error_detail(event.get("error"))
            if _RECONNECT.match(detail):
                self.reconnects += 1
                self._retry = "Codex 重连未恢复：" + detail
                self._answer_after_retry = False
                return None
            self._set_failure("Codex 错误" + (f": {detail}" if detail else ""))
            return None
        # thread.started, turn.started and unknown events carry no safe log text.
        return None

    def finish(self):
        if not self.error and not self._completed:
            self.error = "Codex 没有返回结束事件"
        elif not self.error and not self.text.strip():
            self.error = "Codex 未返回有效内容"
        if self._failure or self._retry:
            self.error = self._failure or self._retry
        self.usage = self._usage if self._completed else None
        return self.error or None

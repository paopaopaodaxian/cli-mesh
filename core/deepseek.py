"""Read DSH headless JSON events without recording reasoning or raw tool payloads."""
import json

_DIAG_LIMIT = 200
_IGNORED = {"thinking", "text", "tool_result", "session"}


def _count(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


class Stream:
    def __init__(self):
        self.text = ""
        self.error = ""
        self.usage = None
        self._final = False
        self._reliable = True
        self._steps = 0
        self._inp = self._out = self._cached = self._total = 0

    def _step(self, usage):
        if not self._reliable:
            return
        if not isinstance(usage, dict):
            self._reliable = False
            return
        keys = ("inputTokens", "outputTokens", "totalTokens", "cacheReadTokens")
        vals = [usage.get(k, 0) if k == "cacheReadTokens" else usage.get(k) for k in keys]
        cache_write = usage.get("cacheWriteTokens", 0)
        if not all(_count(v) for v in vals + [cache_write]):
            self._reliable = False
            return
        inp, out, total, cache_read = vals
        if total != inp + out + cache_read + cache_write:
            self._reliable = False
            return
        self._steps += 1
        self._inp += inp + cache_read + cache_write
        self._out += out
        self._cached += cache_read
        self._total += total

    def feed(self, line):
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
            return raw[:_DIAG_LIMIT]
        if not isinstance(event, dict):
            return None
        typ = event.get("type")
        if not isinstance(typ, str) or typ in _IGNORED:
            return None
        if typ == "tool_call":
            tool = event.get("tool")
            return f"[DeepSeek] {tool[:80]}" if isinstance(tool, str) else None
        if typ == "status":
            if event.get("phase") == "step_end":
                self._step(event.get("usage"))
            return None
        if typ != "final":
            return None
        self._final = True
        text = event.get("text")
        if isinstance(text, str):
            self.text = text
        reason = event.get("reason")
        why = reason.get("kind") if isinstance(reason, dict) else None
        if why != "completed":
            self.error = "DeepSeek 未正常完成" + (f": {str(why)[:80]}" if why else "")
        elif not isinstance(text, str) or not text.strip():
            self.error = "DeepSeek 未返回有效内容"
        return text if isinstance(text, str) and text else None

    def finish(self):
        if not self._final and not self.error:
            self.error = "DeepSeek 没有返回结束事件"
        if self._final and self._reliable and self._steps:
            self.usage = {
                "model": "deepseek",
                "source": "actual",
                "input_tokens": self._inp,
                "output_tokens": self._out,
                "cached_tokens": self._cached,
                "total_tokens": self._total,
            }
        else:
            self.usage = None
        return self.error or None

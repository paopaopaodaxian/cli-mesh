"""Read DSH headless JSON events without recording reasoning or raw tool payloads."""
import json
import re

_DIAG_LIMIT = 200
_IGNORED = {"thinking", "text", "tool_result"}
_SESSION_ID_RE = re.compile(
    r"session-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
)


def _count(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


class Stream:
    def __init__(self):
        self.text = ""
        self.error = ""
        self.usage = None
        self.sid = ""
        self.cwd = ""
        self.context = 0
        self._final = False
        self._reliable = True
        self._steps = 0
        self._inp = self._out = self._cached = self._total = 0
        self._session_seen = False
        self._session_id = None
        self._session_cwd = ""
        self._final_sid = None
        self._sid_problem = False

    @staticmethod
    def _sid_ok(value):
        return isinstance(value, str) and bool(_SESSION_ID_RE.fullmatch(value))

    def _observe_session(self, event):
        sid = event.get("sessionId")
        cwd = event.get("cwd")
        sid_ok = self._sid_ok(sid)
        cwd_ok = isinstance(cwd, str) and bool(cwd.strip())
        if not sid_ok or not cwd_ok:
            self._sid_problem = True
        if self._session_seen:
            if sid != self._session_id or cwd != self._session_cwd:
                self._sid_problem = True
            return
        self._session_seen = True
        self._session_id = sid if sid_ok else None
        self._session_cwd = cwd if cwd_ok else ""
        if sid_ok:
            self.sid = sid
        if cwd_ok:
            self.cwd = cwd

    def _observe_final(self, event):
        sid = event.get("sessionId")
        if not self._sid_ok(sid):
            self._sid_problem = True
            return
        if self._final_sid is None:
            self._final_sid = sid
        elif self._final_sid != sid:
            self._sid_problem = True

    def _step(self, usage):
        if not self._reliable:
            self.context = 0
            return
        if not isinstance(usage, dict):
            self._reliable = False
            self.context = 0
            return
        keys = ("inputTokens", "outputTokens", "totalTokens", "cacheReadTokens")
        vals = [usage.get(k, 0) if k == "cacheReadTokens" else usage.get(k) for k in keys]
        cache_write = usage.get("cacheWriteTokens", 0)
        if not all(_count(v) for v in vals + [cache_write]):
            self._reliable = False
            self.context = 0
            return
        inp, out, total, cache_read = vals
        if total != inp + out + cache_read + cache_write:
            self._reliable = False
            self.context = 0
            return
        self._steps += 1
        self._inp += inp + cache_read + cache_write
        self._out += out
        self._cached += cache_read
        self._total += total
        self.context = total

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
        if not isinstance(typ, str):
            return None
        if typ == "session":
            self._observe_session(event)
            return None
        if typ in _IGNORED:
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
        self._observe_final(event)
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
        if (not self._session_seen or self._sid_problem or self._final_sid is None
                or self._final_sid != self._session_id):
            self.sid = ""
        if not self._reliable:
            self.context = 0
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

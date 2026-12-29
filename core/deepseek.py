"""Read DSH headless JSON events without recording reasoning or raw tool payloads."""
import hashlib
import json
import re
import time

_DIAG_LIMIT = 200
_IGNORED = {"thinking", "text"}
_SESSION_ID_RE = re.compile(
    r"session-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
)


def _count(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


# The log remains useful in a terminal. The drawer pairs the two lines by
# attempt-local sequence number, never by tool name or completion order.
_TOOL = re.compile(r"[a-zA-Z0-9_.:-]{1,80}")
_SECRET = re.compile(
    r"(?i)CLI_MESH_|bearer\b|authorization|(?:api[-_ ]?key|password|passwd|token|secret|cookie|credential)"
    r"\s*(?:[:=]|\s+\S{8})|(?:sk-|gh[pousr]_|AKIA)[\w-]{8,}|[\w-]{32,}|"
    r"(?i:https?://|/Users/|/home/|BEGIN .*PRIVATE KEY)|密码|密钥|令牌"
)
_ACTION = {"read": "读取文件", "write": "写入文件", "edit": "编辑文件",
           "apply_patch": "应用补丁", "bash": "执行命令", "grep": "搜索内容",
           "glob": "查找文件", "ls": "列出目录", "web_search": "搜索网页"}


def _summary(tool, args):
    fallback = _ACTION.get(tool, "调用工具")
    desc = args.get("description")
    if isinstance(desc, str) and 0 < len(desc) <= 512 and desc.strip():
        # Never substitute a command, a patch body or a result for a description.
        if (not _SECRET.search(desc) and not re.search(r"[\x00-\x1f\x7f\ud800-\udfff`$|;<>\u202a-\u202e\u2066-\u2069]", desc)
                and all(not isinstance(args.get(k), str) or not args[k].strip()
                        or args[k].strip() not in desc for k in ("command", "input", "content"))):
            text = " ".join(desc.split())
            return text[:95] + "…" if len(text) > 96 else text
        return fallback
    path = args.get("file_path") or args.get("path")
    if tool == "apply_patch" and isinstance(args.get("input"), str):
        paths = re.findall(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$", args["input"], re.M)
        if len(paths) > 1:
            return f"应用补丁 · {len(paths)} 个文件"
        path = paths[0] if paths else None
    if tool in ("read", "edit", "write", "apply_patch") and isinstance(path, str):
        name = re.split(r"[/\\]", path)[-1]
        if re.fullmatch(r"[\w .()-]{1,64}", name) and not _SECRET.search(name):
            return f"{fallback} · {name}"
    return fallback


class _Activity:
    def __init__(self, *, provider="DeepSeek", summarize=_summary):
        self.provider = provider
        self.summarize = summarize
        self.pending = {}
        self.seq = 0
        self.last = None
        self.streak = 0

    def event(self, event, *, timestamp=None):
        call_id = event.get("callId")
        paired = isinstance(call_id, str) and bool(call_id)
        now = time.monotonic() if timestamp is None else timestamp
        if event["type"] == "tool_call":
            tool = event.get("tool")
            if not isinstance(tool, str) or not _TOOL.fullmatch(tool):
                return None
            args = event.get("input")
            args = args if isinstance(args, dict) else {}
            # Compare the actual operation, ignoring human labels. No inputs or
            # digests are persisted. Empty/unknown arguments cannot prove a repeat.
            # Ancillary fields like a timeout do not change a Bash command.
            if tool == "bash":
                command = args.get("command")
                canonical = command.strip() if isinstance(command, str) else ""
            else:
                params = {k: v for k, v in args.items() if k != "description"}
                canonical = json.dumps(params, sort_keys=True, separators=(",", ":")) if params else ""
            digest = (tool, hashlib.sha256(canonical.encode("utf-8", "replace")).digest()) if canonical else None
            self.streak = self.streak + 1 if digest and digest == self.last else 1
            self.last = digest
            self.seq += 1
            stamp = time.strftime("%H:%M:%S", time.localtime(timestamp))
            row = (self.seq, stamp, tool, self.streak, self.summarize(tool, args))
            if paired:
                self.pending[call_id] = now, row
            status, duration = ("调用" if paired else "未知"), "-"
        else:
            record = self.pending.pop(call_id, None) if paired else None
            if not record:
                return None
            started, row = record
            status = {"completed": "成功", "error": "失败"}.get(str(event.get("status")), "未知")
            elapsed = event.get("durationMs") if self.provider == "Kimi" else None
            duration = f"{elapsed if _count(elapsed) else max(0, round((now - started) * 1000))}ms"
        seq, stamp, tool, repeat, summary = row
        warning = f" · 连续相同 {repeat} 次" if repeat >= 3 else ""
        return f"[{self.provider}] {stamp} #{seq} {tool} {status} {duration}{warning} · {summary}"


class Stream:
    def __init__(self):
        self.activity = _Activity()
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
            # Truncated tool JSON can contain a command or file contents.
            return None if raw.startswith(("{", "[")) else raw[:_DIAG_LIMIT]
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
        if typ in ("tool_call", "tool_result"):
            return self.activity.event(event)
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

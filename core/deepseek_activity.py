"""Read only a selected legacy run's tool events for the local web drawer."""
import json
import re
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from . import deepseek_sessions, history
from .deepseek import _Activity, _SESSION_ID_RE

try:
    from compression import zstd
except ImportError:  # Older Python installations still support live activity.
    zstd = None

_LIMIT = 32 * 1024 * 1024
_BARE = re.compile(r"^\[DeepSeek\] ([\w.:-]+)$", re.M)
_EVENT = re.compile(rb'^\s*\{\s*"type"\s*:\s*"tool/(call|result)"')


def for_drawer(logs, run_id):
    if zstd is None or logs.get("log_pruned") or logs.get("log_truncated"):
        return None
    log = logs.get("log", "")
    tools = tuple(_BARE.findall(log))
    if not tools or len(tools) > 4000 or re.search(r"^\[DeepSeek\] \d\d:", log, re.M):
        return None
    try:
        meta = history.activity_meta(logs, run_id)
        if meta.get("cli") != "deepseek":
            return None
        session = meta["deepseek_session"]
        sid = session["id"]
        if not _SESSION_ID_RE.fullmatch(sid):
            return None
        root = deepseek_sessions._root().resolve()
        paths = list(root.glob("*/" + sid + "/session.v4.jsonl.zstd"))
        if len(paths) != 1 or paths[0].resolve() != paths[0] or not paths[0].is_file():
            return None
        path = paths[0]
        stat = path.stat()
        if stat.st_size > _LIMIT:
            return None
        start, end = (datetime.fromisoformat(meta[k].replace("Z", "+00:00")).timestamp()
                      for k in ("started_at", "ended_at"))
        return _read(path, stat.st_mtime_ns, sid, meta["cwd"], session["turn"], start, end, tools)
    except (OSError, EOFError, ValueError, TypeError, KeyError, AttributeError, OverflowError,
            RecursionError, zstd.ZstdError):
        return None


@lru_cache(maxsize=8)
def _read(path, mtime, sid, cwd, turn, start, end, tools):
    # Cache only the sanitized output. Never feed native content to a model or
    # append it to the original log. Ambiguous or incomplete matches fail closed.
    activity = _Activity()
    lines = []
    with zstd.open(path, "rb") as stream:
        header = json.loads(stream.readline(8192))
        if (header["type"] != "session" or header["id"] != sid or header["version"] != 4
                or Path(header["cwd"]).resolve() != Path(cwd).resolve()):
            return None
        budget = _LIMIT
        while budget > 0:
            raw = stream.readline(budget + 1)
            if not raw:
                break
            budget -= len(raw)
            if budget <= 0:
                return None
            if not _EVENT.match(raw):
                continue
            record = json.loads(raw)
            timestamp = record["time"] / 1000
            data = record["data"]
            if data["turn"] != turn or not start <= timestamp < end + 1:
                continue
            if record["type"] == "tool/call":
                if activity.seq >= len(tools) or tools[activity.seq] != data["name"]:
                    return None
                event = dict(type="tool_call", tool=data["name"], callId=data["callId"],
                             input=json.loads(data["arguments"]))
            else:
                message = data["message"]
                error = message.get("isError")
                status = "error" if error is True else "completed" if error is False else "unknown"
                event = dict(type="tool_result", callId=message["toolCallId"], status=status)
            line = activity.event(event, timestamp=timestamp)
            if line:
                lines.append(line)
    if activity.seq == len(tools) and path.stat().st_mtime_ns == mtime:
        return "\n".join(lines)
    return None

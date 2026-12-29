"""Read scoped Kimi tool events on demand. Never return arguments or tool output."""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from . import history, usage
from .deepseek import _Activity, _SECRET, _summary

_MAX_BYTES = 32 * 1024 * 1024
_MAX_CALLS = 4000
_ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError)
_TOOLS = {
    "read": "读取文件", "write": "写入文件", "edit": "编辑文件",
    "strreplacefile": "替换文件内容", "writefile": "写入文件", "readfile": "读取文件",
    "apply_patch": "应用补丁", "glob": "查找文件", "grep": "搜索内容",
    "todolist": "更新任务清单", "todowrite": "更新任务清单", "searchweb": "搜索网页",
    "fetchurl": "读取网页", "task": "执行子任务", "agent": "调用子代理",
}


def _filename(path):
    if not isinstance(path, str):
        return ""
    name = re.split(r"[/\\]", path.rstrip("/\\"))[-1]
    if name in (".", "..") or name.startswith(".") or _SECRET.search(name):
        return ""
    return name if re.fullmatch(r"[\w .()-]{1,64}", name) else ""


def _shell(command):
    # Commands are data only. Emit fixed labels, never inline shell/script text.
    s = command[:32768].lower()
    if re.search(r"\bnode\s+(--check|-c)\b", s):
        return "检查 JavaScript 语法"
    if re.search(r"\bpython3? -m (py_compile|compileall)\b", s):
        return "检查 Python 语法"
    if re.search(r"\b(?:node|python3?)\s+\S*verify_review_page\.c?js\b", s):
        return "测试评审页双向联动"
    if re.search(r"\bpython3?\s+\S*build_review_view\.py\b", s):
        return "构建并排评审页"
    if re.search(r"\bgit\b[^\n;&|]*\bstatus\b", s):
        return "检查 Git 工作区状态"
    if re.search(r"\bgit\b[^\n;&|]*\bdiff\b", s):
        return "查看文件改动"
    if re.search(r"\b(?:pytest|unittest)\b|\bnode --test\b|\b(?:npm|pnpm|yarn) (?:run )?test\b", s):
        return "运行自动化测试"
    browser = re.search(r"playwright|puppeteer|chrom(?:e|ium)|page\.goto|--headless", s)
    if browser:
        if re.search(r"restor|恢复", s):
            if re.search(r"draft|草稿", s) and re.search(r"right.?rail|右侧面板", s):
                return "调试恢复草稿及右侧面板"
            if re.search(r"trash|recycle|回收站", s):
                return "测试回收站恢复流程"
            if re.search(r"controlled|受控", s):
                return "重新验证受控恢复流程" if re.search(r"retest|rerun|复测", s) else "测试受控恢复流程"
        if re.search(r"settings|设置", s) and re.search(r"history|历史记录", s):
            return "测试设置及历史记录功能"
        if "goto(" in s and re.search(r"pageerror|console\.error|runtime\.exception", s):
            return "加载原型，检查页面错误"
        if "--headless" in s or re.search(r"\.launch\([^)]*headless\s*[:=]\s*true", s):
            return "启动无头浏览器"
        if ".screenshot(" in s:
            return "截取浏览器页面"
        return "运行浏览器脚本"
    if re.match(r"(?:ls|tree)\b", s):
        return "列出目录内容"
    if re.match(r"(?:rg|grep|find)\b", s):
        return "查找文件或内容"
    if re.match(r"(?:cat|head|tail|less)\b", s):
        return "查看文件内容"
    if re.search(r"\bpython3?\b", s):
        if "review-map.json" in s:
            if re.search(r"write_text|\.write\(|json\.dump\(|[\"']w[\"']", s):
                return "更新评审映射文件"
            if "anchor" in s:
                return "检查评审映射锚点"
            # Numeric requirement IDs distinguish batches without showing code.
            ids = list(dict.fromkeys(re.findall(r"\bsrs-(\d{3,6})\b", s)))
            if ids:
                return "检查评审映射 · SRS-" + "、".join(ids[:3]) + (" 等" if len(ids) > 3 else "")
            return "检查评审映射数据"
        if "json.load" in s:
            return "处理 JSON 数据"
        return "运行 Python 脚本"
    if re.search(r"\bnode\b", s):
        return "运行 Node.js 脚本"
    return "执行终端命令"


def _label(tool, args):
    if tool in ("shell", "bash"):
        if args.get("description"):
            return _summary("bash", args)
        command = args.get("command")
        return _shell(command) if isinstance(command, str) else "执行终端命令"
    title = _TOOLS.get(tool, "调用工具")
    if tool not in _TOOLS:
        return title
    if tool == "grep" and isinstance(args.get("pattern"), str):
        for pattern, topic in [(r"restore|恢复", "恢复"), (r"history|历史", "历史记录"),
                               (r"review|评审", "评审"), (r"split|拆分", "拆分"),
                               (r"setting|设置", "设置"), (r"node|节点", "节点")]:
            if re.search(pattern, args["pattern"], re.I):
                title = "搜索" + topic + "相关内容"
                break
    name = _filename(args.get("path") or args.get("file_path"))
    if name:
        title += " · " + name
        offset = args.get("line_offset")
        if tool in ("read", "readfile") and type(offset) is int and 0 < offset < 10**8:
            title += f"（第 {offset} 行起）"
    return title


def _timestamp(value):
    return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000)


def _candidates(base, sid, start):
    if sid:
        yield sid
        return
    # Kimi prints the fresh session ID only at exit. Narrow to newly created
    # folders before opening any state; the exact prompt is also required.
    for folder in base.glob("*/session_*"):
        if folder.is_symlink() or folder.parent.is_symlink():
            continue
        try:
            stamp = folder.stat()
        except OSError:
            continue
        birth = getattr(stamp, "st_birthtime", stamp.st_ctime) * 1000
        if start - 1000 <= birth <= start + 60000:
            yield folder.name


def for_drawer(logs, run_id):
    if logs.get("log_pruned"):
        return None
    try:
        meta = history.activity_meta(logs, run_id)
        if meta.get("cli") != "kimi":
            return None
        session = meta["kimi_session"]
        turn = session["turn"] - 1
        sid = session.get("id", "")
        if turn < 0 or (not sid and (turn != 0 or meta.get("status") != "running")):
            return None
        cwd = (meta.get("workspace") or {}).get("path") or meta["cwd"]
        start = _timestamp(meta["started_at"])
        end = _timestamp(meta["ended_at"]) + 1000 if meta.get("ended_at") else None
        signature = session.get("prompt_sha256")
        if not sid and not signature:
            # Already running when upgraded. Reconstruct only the exact Mesh prompt.
            from .execution import _command
            prompt = _command(meta, Path(cwd), meta.get("inputs") or meta.get("parent_ids"))[3]
            signature = hashlib.sha256(prompt.encode()).hexdigest()
        base = Path(os.getenv("CLI_MESH_KIMI_SESSIONS") or Path.home()/".kimi-code/sessions").resolve()
        match = None
        for candidate in _candidates(base, sid, start):
            try:
                wire = usage._wire(candidate, cwd, base)
                if not wire or wire.resolve() != wire or (wire.parents[2]/"state.json").is_symlink():
                    continue
                st = wire.stat()
                if not wire.is_file() or st.st_size > _MAX_BYTES:
                    continue
                events = _read(wire, st.st_ino, st.st_mtime_ns, st.st_size, turn, start, end, signature)
            except _ERRORS:
                continue
            if events is not None:
                if match is not None:  # indistinguishable parallel attempts
                    return None
                match = events
        return match or None
    except _ERRORS:
        return None


@lru_cache(maxsize=12)
def _read(wire, inode, mtime, size, turn, start, end, signature):
    # Cache sanitized rows only. Stop at the next turn, even on a reused lane.
    activity = _Activity(provider="Kimi", summarize=_label)
    selected = False
    rows = []
    with wire.open("rb") as f:
        while f.tell() < size:
            line = f.readline(size - f.tell())
            if not line.endswith(b"\n"):
                break
            if b'"turn.prompt"' in line:
                rec = json.loads(line)
                if rec.get("type") == "turn.prompt":
                    if selected:
                        break
                    if rec["turnId"] != turn:
                        continue
                    if rec["time"] < start or (end is not None and rec["time"] >= end):
                        return None
                    if signature:
                        parts = rec["input"]
                        if (len(parts) != 1 or parts[0]["type"] != "text"
                                or hashlib.sha256(parts[0]["text"].encode()).hexdigest() != signature):
                            return None
                    selected = True
                    continue
            if not selected or b'"context.append_loop_event"' not in line:
                continue
            if b'"tool.call"' not in line and b'"tool.result"' not in line:
                continue
            rec = json.loads(line)
            if rec.get("type") != "context.append_loop_event" or rec.get("agentId", "main") != "main":
                continue
            when = rec["time"]
            if when < start or (end is not None and when >= end):
                continue
            e = rec["event"]
            if str(e.get("turnId", turn)) != str(turn):
                continue
            if e.get("type") == "tool.call":
                if activity.seq >= _MAX_CALLS:
                    return None
                tool = e["name"].lower()
                event = dict(type="tool_call", tool="bash" if tool == "shell" else tool,
                             callId=e.get("toolCallId"), input=e.get("args"))
            elif e.get("type") == "tool.result":
                result = e["result"]
                error = result.get("isError")
                status = "error" if error is True else "completed" if error is False else "unknown"
                event = dict(type="tool_result", callId=e.get("toolCallId"), status=status,
                             durationMs=result.get("durationMs"))
            else:
                continue
            row = activity.event(event, timestamp=when / 1000)
            if row:
                rows.append(row)
    if selected:
        return "\n".join(rows)

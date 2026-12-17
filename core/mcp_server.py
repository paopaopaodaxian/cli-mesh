"""CLI Mesh stdio JSON-RPC 2.0 MCP Server (pure Python standard library)."""

from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import control, kimi_sessions, runner, store

_CORE_DIR = Path(__file__).resolve().parent
_WATCHED_CORE_FILES: Dict[str, Path] = {
    "store": _CORE_DIR / "store.py",
    "runner": _CORE_DIR / "runner.py",
    **{name: _CORE_DIR / (name + ".py") for name in
       ("brief", "control", "execution", "scheduler", "deepseek", "mcp_server")},
}


def _snapshot_core_mtimes() -> Dict[str, int]:
    snap: Dict[str, int] = {}
    for key, path in _WATCHED_CORE_FILES.items():
        try:
            snap[key] = os.stat(path).st_mtime_ns
        except OSError:
            snap[key] = 0
    return snap


_CORE_MTIMES: Dict[str, int] = _snapshot_core_mtimes()


def _maybe_reload_core() -> bool:
    """Refresh the dispatcher between requests, never during a running job."""
    global store, runner, _CORE_MTIMES
    current = _snapshot_core_mtimes()
    if current == _CORE_MTIMES:
        return False
    store = importlib.reload(store)
    runner = importlib.reload(runner)
    for name in ("brief", "control", "deepseek", "execution", "scheduler", "mcp_server"):
        module = sys.modules.get(f"{__package__}.{name}")
        if module and current[name] != _CORE_MTIMES.get(name):
            importlib.reload(module)
    _CORE_MTIMES = current
    return True

SERVER_INFO = {
    "name": "cli-mesh",
    "version": "0.9.0",
}

PROTOCOL_VERSION = "2024-11-05"

def _tool(name, description, required, optional="", **extra):
    fields = {key: {"type": "string"} for key in (required + " " + optional).split()}
    fields.update(extra)
    return {"name": name, "description": description, "inputSchema": {
        "type": "object", "properties": fields, "required": required.split()}}


_IDS = "session_id canvas_id"
_LIST = {"type": "array", "items": {"type": "string"}}
_BOOL = {"type": "boolean"}
_VIEW = {"type": "string", "enum": list(control.VIEWS)}
TOOLS: List[Dict[str, Any]] = [
    _tool("create_canvas", "Codex/AGY 传对话 UUID、initiator，默认复用 main。后续用返回的 session_id。",
          "", "session_id initiator title canvas_name canvas_id root_label root_prompt root_node_id"),
    _tool("dispatch_cli", "默认 cli=auto，普通任务先 DeepSeek，失败由 Kimi 接手一次。仅精确的 git status --short 和 git diff --stat 走 Shell。显式指定模型则固定。"
          "Kimi 默认续用同对话同目录，kimi_lane 固定工作线，kimi_fresh 独立执行。"
          "并行用 background=true，依赖用 parent_ids。isolated 需干净 Git 根目录和相对 artifacts；"
          "integration 需隔离父任务、shell、prompt=:、verify_cmd，人工批准写回。默认 result，完整用 full。",
          "session_id label prompt", "cli canvas_id node_id cwd verify_cmd", parent_ids=_LIST, artifacts=_LIST,
          background=_BOOL, require_review=_BOOL, allow_overlap=_BOOL, view=_VIEW,
          kimi_lane={"type":"string","pattern":f"^{kimi_sessions.LANE_PATTERN}$"}, kimi_fresh=_BOOL,
          idle_timeout={"type":"integer","minimum":0},
          max_retries={"type":"integer","minimum":0,"maximum":2},
          workspace_mode={"type":"string","enum":["shared","isolated","integration"]}),
    _tool("get_canvas_status", "默认精简无日志。带 canvas_id 和 wait_seconds=45 一次等待结束或待确认；"
          "since=上次 revision 时等变化。result 看交接，full 看详情，usage 看用量。",
          "session_id", "canvas_id since", node_ids=_LIST,
          wait_seconds={"type":"integer","minimum":0,"maximum":60},
          view={"type":"string","enum":[*control.VIEWS, "usage"]}),
    _tool("recheck_artifacts", "缺失产物先 preview 查找同名路径和后续成功 Shell 复验。核对命令和日志后，"
          "confirm 传所选 fingerprint、paths 原路径到实际路径的映射和 reason。不重跑。",
          _IDS + " node_id run_id", "fingerprint reason",
          action={"type":"string","enum":["preview","confirm"]},
          paths={"type":"object","additionalProperties":{"type":"string"}}),
    _tool("get_node_runs", "默认简版历史。指定 run_id 才取日志，默认末20行，full 取原始数据。",
          _IDS + " node_id", "run_id", tail={"type":"integer","minimum":0}, view=_VIEW),
]


def _handle_tool_call(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    if name == "create_canvas":
        raw_sid = str(arguments.get("session_id") or "").strip()
        raw_initiator = str(arguments.get("initiator") or "").strip()
        inferred_title: Optional[str] = None
        if raw_sid and raw_sid.lower() != "auto":
            initiator = store.normalize_initiator(raw_initiator or "mcp")
            sid = store.normalize_session_id(raw_sid, initiator)
        else:
            auto_sid, auto_init = store.resolve_auto_session_context(raw_initiator)
            if raw_initiator and raw_initiator.lower() != "mcp":
                initiator = store.normalize_initiator(raw_initiator)
            else:
                initiator = store.normalize_initiator(auto_init or raw_initiator or "mcp")
            sid = auto_sid or None
            if not sid:
                inferred_sid, inferred_title = store.infer_active_session_from_db(initiator)
                if inferred_sid:
                    sid = inferred_sid

        if sid and not inferred_title and (sid.startswith("agy_") or sid.startswith("codex_")):
            if not (store._session_dir(sid) / "session.json").exists():
                inferred_title = store.lookup_client_title(sid)

        canvas_name = arguments.get("canvas_name") or arguments.get("name") or ""
        session_title = (
            inferred_title
            if inferred_title
            else (arguments.get("title") or canvas_name or "")
        )
        session = store.create_or_get_session(
            session_id=sid,
            title=session_title,
            initiator=initiator,
        )
        canvas = store.open_board(session, canvas_name, arguments.get("canvas_id"))
        result: Dict[str, Any] = {"session": session, "canvas": canvas}
        if arguments.get("root_label"):
            root_node = store.create_node(
                session_id=session["session_id"],
                canvas_id=canvas["canvas_id"],
                parent_ids=[],
                cli=session["initiator"],
                label=arguments["root_label"],
                prompt=arguments.get("root_prompt") or "",
                command="",
                cwd="",
                layer=0,
                status="done",
                node_id=arguments.get("root_node_id") or "root", reuse_root=canvas["canvas_id"] == "main",
            )
            result["root_node"] = control.receipt(root_node, "compact")
        return result

    if name == "dispatch_cli":
        view = control.view_of(arguments, "result")
        max_retries = arguments.get("max_retries", 0)
        if (
            isinstance(max_retries, bool)
            or not isinstance(max_retries, int)
            or not 0 <= max_retries <= 2
        ):
            raise ValueError("max_retries must be an integer between 0 and 2")
        node = runner.run_node(
            session_id=arguments["session_id"],
            canvas_id=store.dispatch_canvas_id(arguments["session_id"], arguments.get("canvas_id")),
            cli=arguments.get("cli", "auto"),
            label=arguments["label"],
            prompt=arguments["prompt"],
            parent_ids=arguments.get("parent_ids"),
            cwd=arguments.get("cwd"),
            timeout=None,
            kimi_lane=arguments.get("kimi_lane"), kimi_fresh=arguments.get("kimi_fresh", False),
            idle_timeout=arguments.get("idle_timeout"),
            artifacts=arguments.get("artifacts"),
            node_id=arguments.get("node_id"),
            allow_overlap=arguments.get("allow_overlap", False),
            background=arguments.get("background", False),
            max_retries=max_retries,
            verify_cmd=arguments.get("verify_cmd"),
            workspace_mode=arguments.get("workspace_mode", "shared"),
            require_review=arguments.get("require_review", False),
        )
        return {"node": control.receipt(node, view)}

    if name == "recheck_artifacts":
        from . import recheck
        return recheck.process(arguments["session_id"], arguments["canvas_id"], arguments["node_id"], arguments)
    if name == "get_node_runs":
        return control.runs(arguments)
    if name == "get_canvas_status":
        return control.status(arguments)

    raise ValueError(f"Unknown tool: {name}")


def handle_rpc_request(req: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    req_id = req.get("id")
    method = req.get("method")
    params = req.get("params") or {}

    # Notifications have no id and expect no response
    if method == "notifications/initialized" or (
        req_id is None and str(method).startswith("notifications/")
    ):
        return None

    try:
        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": SERVER_INFO,
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": TOOLS},
            }

        if method == "tools/call":
            _maybe_reload_core()
            tool_name = params.get("name", "")
            tool_args = params.get("arguments") or {}
            try:
                data = _handle_tool_call(tool_name, tool_args)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(data, ensure_ascii=False, separators=(",", ":")),
                            }
                        ],
                        "isError": False,
                    },
                }
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": str(exc)}],
                        "isError": True,
                    },
                }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    except Exception as exc:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32603, "message": str(exc)},
        }


def run_stdio_server() -> None:
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue

        resp = handle_rpc_request(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()

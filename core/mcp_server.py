"""CLI Mesh stdio JSON-RPC 2.0 MCP Server (pure Python standard library)."""

from __future__ import annotations

import importlib
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import control, delivery, kimi_sessions, runner, store

_CORE_DIR = Path(__file__).resolve().parent
_WATCHED_CORE_FILES: Dict[str, Path] = {
    "store": _CORE_DIR / "store.py",
    "runner": _CORE_DIR / "runner.py",
    **{name: _CORE_DIR / (name + ".py") for name in
       ("delivery", "codex_stream", "change_evidence", "usage", "native_usage", "brief", "shell_preview", "task_events", "handoff", "control", "execution", "scheduler", "recovery", "checks", "recheck", "issues", "batch", "deepseek", "deepseek_sessions", "context", "rollup", "mcp_server")},
}


def _snapshot_core_mtimes() -> Dict[str, int]:
    snap: Dict[str, int] = {}
    for key, path in _WATCHED_CORE_FILES.items():
        try:
            snap[key] = os.stat(path).st_mtime_ns
        except OSError:
            snap[key] = 0
    return snap


# A running pre-upgrade dispatcher reloads this module last. Refresh newly
# watched imports before it serves that very first call with mixed versions.
for _added in _WATCHED_CORE_FILES.keys() - globals().get("_CORE_MTIMES", _WATCHED_CORE_FILES).keys():
    if _added != "mcp_server" and (_module := sys.modules.get(f"{__package__}.{_added}")):
        importlib.reload(_module)

_CORE_MTIMES: Dict[str, int] = _snapshot_core_mtimes()


def _maybe_reload_core() -> bool:
    """Refresh the dispatcher between requests, never during a running job."""
    global store, runner, _CORE_MTIMES
    current = _snapshot_core_mtimes()
    if current == _CORE_MTIMES:
        return False
    store = importlib.reload(store)
    runner = importlib.reload(runner)
    for name in ("delivery", "codex_stream", "change_evidence", "usage", "native_usage", "brief", "shell_preview", "task_events", "handoff", "control", "deepseek", "deepseek_sessions", "context", "rollup", "execution", "scheduler", "recovery", "checks", "recheck", "issues", "batch", "mcp_server"):
        module = sys.modules.get(f"{__package__}.{name}")
        if module and current[name] != _CORE_MTIMES.get(name):
            importlib.reload(module)
    _CORE_MTIMES = current
    return True

SERVER_INFO = {
    "name": "cli-mesh",
    "version": "0.14.0",
}

PROTOCOL_VERSION = "2024-11-05"

def _tool(name, description, required, optional="", **extra):
    fields = {key: {"type": "string"} for key in (required + " " + optional).split()}
    fields.update(extra)
    return {"name": name, "description": description, "inputSchema": {
        "type": "object", "properties": fields, "required": required.split()}}


_IDS = "session_id canvas_id"
_LIST = {"type": "array", "items": {"type": "string"}}
_RECEIPT = {"type": "string", "enum": list(control.brief.RECEIPTS), "default": "delta"}
_BOOL = {"type": "boolean"}
_VIEW = {"type": "string", "enum": list(control.VIEWS)}
TOOLS: List[Dict[str, Any]] = [
    _tool("create_canvas", "Codex/AGY 传对话 UUID、initiator，默认复用 main。后续用返回的 session_id。",
          "", "session_id initiator title canvas_name canvas_id root_label root_prompt root_node_id"),
    _tool("dispatch_cli", "默认 cli=auto，普通任务先 DeepSeek，失败由 Kimi 接手一次。显式传 cli=deepseek、cli=kimi 或 cli=agy 可固定执行方。auto 仅对 git status --short 和 git diff --stat 走 Shell。显式 shell 简单 rg/grep/git grep/ls 直接看 shell_preview。"
          "方案评审用 task_type=discussion 只读返回正文。改动用 code/document/bugfix/prototype，传 risk_level=low/medium/high，按风险独立终验。"
          "同一目标的定位、修改、自测合为一次，可传 steps。声明 artifacts。verify_cmd 只读，生成文件放在执行阶段。跨文件联测同批加依赖节点。多项用 dispatch_batch，派完调一次 wait_for_tasks，勿定时查询。DeepSeek 优先复用空闲会话，不够时新开。连续任务可用 deepseek_lane/kimi_lane 选线，deepseek_fresh/kimi_fresh 独立执行。"
          "仅真实依赖传 parent_ids，单上游优先续接。isolated 需干净 Git 根目录和相对 artifacts；"
          "integration 需隔离父任务、shell、prompt=:、verify_cmd，人工批准写回。默认 result，完整用 full。",
          "session_id label prompt", "cli canvas_id node_id cwd verify_cmd", parent_ids=_LIST, artifacts=_LIST,
          task_type={"type":"string","enum":list(delivery.TYPES)}, risk_level={"type":"string","enum":list(delivery.RISKS)},
          steps={**_LIST, "minItems": 1}, background=_BOOL, require_review=_BOOL, allow_overlap=_BOOL, view=_VIEW,
          kimi_lane={"type":"string","pattern":f"^{kimi_sessions.LANE_PATTERN}$"}, kimi_fresh=_BOOL,
          deepseek_lane={"type":"string","pattern":f"^{kimi_sessions.LANE_PATTERN}$"}, deepseek_fresh=_BOOL,
          idle_timeout={"type":"integer","minimum":0},
          max_retries={"type":"integer","minimum":0,"maximum":2},
          workspace_mode={"type":"string","enum":["shared","isolated","integration"]}),
    _tool("wait_for_tasks", "后台任务全部派发后，传本批所有节点 ID 一次等待。整批收尾后一次返回 acceptance 汇总和节点自测证据，按 focus 终验。验收异常用 recheck_artifacts，局部通过不得报全部完成。默认 delta 返回 discussion 正文或本轮变更、自测、差异及复验。按 delivery.review 独立核验，更多差异用 get_node_runs view=delivery。compact 和 full 兼容旧回执。人工确认可提前返回。"
          "不用 schedule 或轮询。可并行处理其他工作。超时仅结束等待，未结束的任务继续。",
          _IDS + " node_ids", node_ids={**_LIST, "minItems":1}, receipt=_RECEIPT,
          timeout_seconds={"type":"integer","minimum":1,"maximum":7200,"default":540}),
    _tool("get_canvas_status", "手动查询，默认精简无日志，批量等待请用 wait_for_tasks。wait_seconds 超过 60 秒时，须指定 node_ids，按 wait_for_tasks 返回批次事件。"
          "since=上次 revision 时等变化。result 看交接，full 看详情，usage 看用量。",
          "session_id", "canvas_id since", node_ids=_LIST, receipt=_RECEIPT,
          wait_seconds={"type":"integer","minimum":0,"maximum":7200},
          view={"type":"string","enum":[*control.VIEWS, "usage"]}),
    _tool("recover_tasks", "仅对可安全重做的失败任务使用。先 preview 核对本轮及尚未启动的阻塞下游，排除已替代任务。"
          "确认可重做后用相同参数和 fingerprint 调 confirm，原 ID 按依赖重排，返回 node_ids 一次 wait_for_tasks。"
          "idle_timeout 只覆盖首节点。产物已交付时优先复验。",
          _IDS + " node_id run_id action", "fingerprint",
          action={"type":"string","enum":["preview","confirm"]},
          idle_timeout={"type":"integer","minimum":0}),
    _tool("recheck_artifacts", "验收异常用 verify + 新只读 verify_cmd 复验当前产物。检查证据和日志，覆盖全部要求用 confirm，部分通过用 partial，均传 fingerprint 和 reason。"
          "缺失产物先 preview 查找同名路径和后续成功 Shell 复验。核对命令和日志后，"
          "confirm 传所选 fingerprint、paths 原路径到实际路径的映射和 reason。不重跑。",
          _IDS + " node_id run_id", "fingerprint reason verify_cmd",
          action={"type":"string","enum":["preview","verify","partial","confirm"]},
          paths={"type":"object","additionalProperties":{"type":"string"}}),
    _tool("get_node_runs", "view=delivery 按轮取交付正文或差异和复验证据，不取日志。默认简版历史。指定 run_id 才取日志，默认末20行，full 取原始数据。",
          _IDS + " node_id", "run_id", tail={"type":"integer","minimum":0}, view={"type":"string","enum":[*control.VIEWS,"delivery"]}),
]


_single = next(t for t in TOOLS if t["name"] == "dispatch_cli")["inputSchema"]["properties"]
TOOLS.append(_tool(
    "dispatch_batch", "独立目标一次并行派发，每个目标用 steps 合并定位、修改、自测，不为复用串行。公共背景放 shared_context（不传给 Shell）。"
    "讨论用 task_type=discussion 返回正文。改动用 code/document/bugfix/prototype 和 risk_level。每项使用画布内唯一 node_id、label、prompt 和可选 artifacts、只读 verify_cmd。"
    "仅真实依赖传 parent_ids。默认 auto 先 DeepSeek。相同 ID 和参数复用已有记录。"
    "检查 errors，用返回的全部 node_ids 一次 wait_for_tasks。",
    _IDS + " tasks", "cli cwd shared_context",
    tasks={"type": "array", "minItems": 1, "items": {
        "type": "object", "required": ["node_id", "label", "prompt"],
        "additionalProperties": False, "properties": {
            k: v for k, v in _single.items()
            if k not in ("session_id", "canvas_id", "view", "background")}}}))


# Retain the last advertised catalogue and writer across importlib.reload.
# Pre-upgrade stdio loops lack the callback, but still call the new dispatcher.
_send_rpc = globals().get("_send_rpc")
_catalogue = globals().get("_catalogue")


def _announce_catalogue():
    global _catalogue
    if _catalogue == TOOLS:
        return
    _catalogue = TOOLS
    notice = {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}
    if _send_rpc:
        _send_rpc(notice)
    elif sys.argv[1:] == ["mcp"] and Path(sys.argv[0]).name == "cli_mesh.py":
        # Compatibility with the original synchronous stdio loop.
        print(json.dumps(notice), flush=True)


def _batch_wait(name, args):
    # Clients with an older cached tool inventory can still reach the same waiter.
    seconds = args.get("wait_seconds") if isinstance(args, dict) else None
    return name == "wait_for_tasks" or (
        name == "get_canvas_status" and type(seconds) is int and seconds > 60)


def _handle_tool_call(name: str, arguments: Dict[str, Any], cancel=None) -> Dict[str, Any]:
    if cancel is None:
        _announce_catalogue()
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

    if name == "dispatch_batch":
        from . import batch
        return batch.dispatch(arguments)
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
            steps=arguments.get("steps"), task_type=arguments.get("task_type"),
            risk_level=arguments.get("risk_level"),
            parent_ids=arguments.get("parent_ids"),
            cwd=arguments.get("cwd"),
            timeout=None,
            kimi_lane=arguments.get("kimi_lane"), kimi_fresh=arguments.get("kimi_fresh", False),
            deepseek_lane=arguments.get("deepseek_lane"), deepseek_fresh=arguments.get("deepseek_fresh", False),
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

    if name == "recover_tasks":
        from . import recovery
        return recovery.process(arguments["session_id"], arguments["canvas_id"], arguments["node_id"], arguments)

    if name == "recheck_artifacts":
        from . import recheck
        handler = recheck.verify if arguments.get("action") == "verify" else recheck.process
        return handler(arguments["session_id"], arguments["canvas_id"], arguments["node_id"], arguments)
    if name == "get_node_runs":
        return control.runs(arguments)
    if _batch_wait(name, arguments):
        if name == "get_canvas_status":
            if arguments.get("since") or arguments.get("view", "compact") != "compact":
                raise ValueError("批次等待仅支持 compact，不能同时使用 since")
            if not arguments.get("canvas_id"):
                raise ValueError("批次等待需指定 canvas_id")
            arguments = dict(arguments, timeout_seconds=arguments["wait_seconds"])
        return control.wait_for_tasks(arguments, cancel)
    if name == "get_canvas_status":
        result = control.status(arguments)
        # Existing chats can still be using an old tool list or an armed timer.
        # Provide a ready-to-use continuation only for a direct progress query.
        if (arguments.get("view", "compact") in ("compact", "result")
                and not arguments.get("wait_seconds") and not arguments.get("since")):
            canvas = result.get("canvas", {})
            active = [n["node_id"] for n in canvas.get("nodes", [])
                      if n.get("status") in ("queued", "running")]
            if active:
                result["next_wait"] = {
                    "tool": "wait_for_tasks",
                    "arguments": {"session_id": result["session"]["session_id"],
                                  "canvas_id": canvas["canvas_id"], "node_ids": active},
                    "description": "一次后台等待完成或异常通知，无需 schedule 或重复查询"}
        return result

    raise ValueError(f"Unknown tool: {name}")


def handle_rpc_request(req: Dict[str, Any], cancel=None) -> Optional[Dict[str, Any]]:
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
                    "capabilities": {"tools": {"listChanged": True}},
                    "serverInfo": SERVER_INFO,
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            global _catalogue
            _maybe_reload_core()
            _catalogue = TOOLS
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": TOOLS},
            }

        if method == "tools/call":
            if cancel is None:
                _maybe_reload_core()
            tool_name = params.get("name", "")
            tool_args = params.get("arguments") or {}
            try:
                data = _handle_tool_call(tool_name, tool_args, cancel)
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
    global _catalogue
    _catalogue = TOOLS
    # Waiting must not block later dispatches, pings or cancellation on this pipe.
    lock = threading.RLock()
    pending = {}

    def send(resp):
        if resp is not None:
            with lock:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()

    global _send_rpc
    _send_rpc = send

    def listen(request, token):
        result = handle_rpc_request(request, token)
        with lock:
            if pending.get(request["id"]) is token:
                pending.pop(request["id"])
                send(result)

    try:
        for line in sys.stdin:
            if not line.strip():
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError as exc:
                send({"jsonrpc":"2.0", "id":None, "error":{"code":-32700, "message":str(exc)}})
                continue
            params = req.get("params") or {}
            if req.get("method") == "notifications/cancelled":
                with lock:
                    token = pending.pop(params.get("requestId"), None)
                    if token:
                        token.set()
                continue
            if req.get("method") == "tools/call" and _batch_wait(params.get("name"), params.get("arguments") or {}):
                rid = req.get("id")
                with lock:
                    if not isinstance(rid, (str, int)) or rid in pending or len(pending) >= 32:
                        send({"jsonrpc":"2.0", "id":rid, "error":{"code":-32600, "message":"无效或过多的等待请求"}})
                        continue
                    pending[rid] = token = threading.Event()
                threading.Thread(target=listen, args=(req, token), daemon=True).start()
                continue
            send(handle_rpc_request(req))
    finally:
        with lock:
            for token in pending.values():
                token.set()
            pending.clear()
            _send_rpc = None

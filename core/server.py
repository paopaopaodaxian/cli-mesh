"""CLI Mesh HTTP + SSE server (pure Python standard library)."""

from __future__ import annotations

import json
import os
import queue
import threading
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional

from . import agy_sync, codex_sync, deepseek_activity, history, kimi_activity, recheck, review, runner, store

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WEB_INDEX_PATH = PROJECT_ROOT / "web" / "index.html"


def _compute_code_mtime() -> int:
    core_dir = PROJECT_ROOT / "core"
    mtimes = [
        int(p.stat().st_mtime)
        for p in core_dir.glob("*.py")
        if p.is_file()
    ]
    return max(mtimes) if mtimes else 0


SERVER_CODE_MTIME = _compute_code_mtime()

PLACEHOLDER_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <title>CLI Mesh</title>
  <style>
    body { font-family: -apple-system, BlinkMacSystemFont, sans-serif; margin: 48px auto; max-width: 640px; color: #1f2937; line-height: 1.6; }
    code { background: #f3f4f6; padding: 2px 6px; border-radius: 4px; }
  </style>
</head>
<body>
  <h1>CLI Mesh 后端已运行</h1>
  <p>前端页面 <code>web/index.html</code> 尚未创建，后端 API 与 SSE 均已就绪。</p>
  <ul>
    <li>健康检查：<code>GET /api/health</code></li>
    <li>会话列表：<code>GET /api/sessions</code></li>
    <li>适配表：<code>GET /api/adapters</code></li>
    <li>实时事件流：<code>GET /api/stream</code></li>
  </ul>
</body>
</html>
"""


class CliMeshHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address, RequestHandlerClass):
        super().__init__(server_address, RequestHandlerClass)
        self.shutdown_event = threading.Event()


class CliMeshRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def handle(self) -> None:
        try:
            super().handle()
        except (ConnectionResetError, BrokenPipeError):
            pass

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Keep stdout clean; silence default access logs unless CLI_MESH_VERBOSE=1
        import os

        if os.environ.get("CLI_MESH_VERBOSE") == "1":
            super().log_message(format, *args)

    def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
        body = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, status: int, html: str) -> None:
        body = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        if not raw.strip():
            return {}
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("Request body must be a JSON object")
        return parsed

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        try:
            if path == "/" or path == "/index.html":
                if WEB_INDEX_PATH.exists():
                    self._send_html(
                        HTTPStatus.OK, WEB_INDEX_PATH.read_text(encoding="utf-8")
                    )
                else:
                    self._send_html(HTTPStatus.OK, PLACEHOLDER_HTML)
                return

            if path in ("/activity.js", "/delivery.js", "/review.js", "/usage.js", "/recheck.js", "/context.js", "/issues.js", "/dispatch.js", "/agent.js", "/groups.js", "/layout.js", "/scene.js", "/camera.js", "/board.js", "/turns.js"):
                js = WEB_INDEX_PATH.with_name(path[1:]).read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/javascript; charset=utf-8")
                self.send_header("Content-Length", str(len(js)))
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self.wfile.write(js)
                return

            if path == "/api/hud":
                from . import hud
                self._send_json(HTTPStatus.OK, hud.snapshot())
                return

            if path in ("/hud", "/hud.html"):
                self._send_html(HTTPStatus.OK, WEB_INDEX_PATH.with_name("hud.html").read_text(encoding="utf-8"))
                return

            if path in ("/hud.js", "/hud-model.js", "/hud-flight.js", "/hud.css", "/hud-icon.png"):
                filename = "cli-mesh.png" if path == "/hud-icon.png" else path[1:]
                types = {".js": "text/javascript", ".css": "text/css", ".png": "image/png"}
                asset = WEB_INDEX_PATH.with_name(filename)
                content = asset.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", types[asset.suffix])
                self.send_header("Content-Length", str(len(content)))
                self.send_header("Cache-Control", "no-cache")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(content)
                return

            if path == "/api/reviews":
                self._send_json(HTTPStatus.OK, {"items": review.pending()})
                return

            if path == "/favicon.ico":
                self.send_response(HTTPStatus.NO_CONTENT)
                self.end_headers()
                return

            if path == "/api/health":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "version": "0.14.0",
                        "home": str(store.get_home()),
                        "code_mtime": SERVER_CODE_MTIME,
                    },
                )
                return

            if path == "/api/adapters":
                self._send_json(
                    HTTPStatus.OK,
                    {"adapters": runner.load_display_adapters()},
                )
                return

            if path == "/api/sessions":
                initiator = (query.get("initiator") or [None])[0]
                sort_by = (query.get("sort") or ["smart"])[0] or "smart"
                sessions = store.list_sessions(initiator=initiator, sort_by=sort_by)
                self._send_json(HTTPStatus.OK, {"sessions": sessions})
                return

            if path == "/api/stream":
                self._handle_sse()
                return

            parts = [urllib.parse.unquote(p) for p in path.strip("/").split("/") if p]

            if len(parts) == 4 and parts[:2] == ["api", "sessions"] and parts[3] == "usage":
                from . import usage
                self._send_json(HTTPStatus.OK, usage.report(parts[2]))
                return

            if len(parts) == 4 and parts[:2] == ["api", "sessions"] and parts[3] in ("context", "digest"):
                if parts[3] == "context":
                    from . import context
                    self._send_json(HTTPStatus.OK, context.report(parts[2]))
                else:
                    from . import digest
                    detail = store.get_session_detail(parts[2], include_logs=False)
                    self._send_json(HTTPStatus.OK, {"text": digest.build(detail)})
                return

            if len(parts) == 4 and parts[:2] == ["api", "sessions"] and parts[3] == "issues":
                from . import issues
                self._send_json(HTTPStatus.OK, issues.listing(parts[2]))
                return

            # GET /api/sessions/<session_id>
            if len(parts) == 3 and parts[0] == "api" and parts[1] == "sessions":
                detail = store.get_session_detail(parts[2])
                if "controller_usage" in detail["session"] and os.getenv("CLI_MESH_DISABLE_AGY_SYNC") != "1":
                    from . import controller_turns
                    detail["timeline"] = controller_turns.for_session(parts[2])
                self._send_json(HTTPStatus.OK, detail)
                return

            if len(parts) == 6 and parts[:2] == ["api", "nodes"] and parts[5] == "preview":
                run_id = (query.get("run_id") or [""])[0]
                self._send_json(HTTPStatus.OK, review.preview(*parts[2:5], run_id))
                return

            # GET /api/nodes/<session_id>/<canvas_id>/<node_id>/runs
            if (
                len(parts) == 6
                and parts[0] == "api"
                and parts[1] == "nodes"
                and parts[5] == "runs"
            ):
                runs = history.list_runs(parts[2], parts[3], parts[4])
                self._send_json(HTTPStatus.OK, {"runs": runs})
                return

            # GET /api/nodes/<session_id>/<canvas_id>/<node_id>/logs
            if (
                len(parts) == 6
                and parts[0] == "api"
                and parts[1] == "nodes"
                and parts[5] == "logs"
            ):
                tail_param = (query.get("tail") or [None])[0]
                tail: Optional[int] = None
                if tail_param is not None and tail_param != "":
                    tail = int(tail_param)
                run_id = (query.get("run_id") or [None])[0]
                if run_id:
                    logs = history.read_logs(
                        parts[2], parts[3], parts[4], run_id, tail=tail
                    )
                else:
                    logs = store.read_logs(parts[2], parts[3], parts[4], tail=tail)
                mode = (query.get("activity") or [""])[0]
                if run_id and tail is None and mode in ("1", "kimi"):
                    provider = kimi_activity if mode == "kimi" else deepseek_activity
                    activity = provider.for_drawer(logs, run_id)
                    if activity:
                        logs["activity_log"] = activity
                self._send_json(HTTPStatus.OK, logs)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Not found: {path}"})
        except FileNotFoundError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        parts = [urllib.parse.unquote(p) for p in path.strip("/").split("/") if p]

        try:
            body = self._read_json_body()

            calibration = len(parts) == 4 and parts[:2] == ["api", "sessions"] and parts[3] == "context"
            if calibration or (len(parts) == 6 and parts[:2] == ["api", "nodes"]
                               and parts[5] in ("decision", "recheck", "resolution", "recover")):
                port = self.server.server_port
                hosts = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}
                host = self.headers.get("Host")
                if (self.client_address[0] not in ("127.0.0.1", "::1") or host not in hosts
                        or self.headers.get("Origin") != f"http://{host}"
                        or self.headers.get_content_type() != "application/json"
                        or self.headers.get("X-CLI-Mesh-Review") != "1"):
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "请从本机观测台确认"})
                    return
                if calibration:
                    from . import context
                    self._send_json(HTTPStatus.OK, context.calibrate(parts[2], body))
                    return
                if parts[5] == "resolution":
                    from . import issues
                    self._send_json(HTTPStatus.OK, issues.mark(*parts[2:5], body))
                    return
                if parts[5] == "recover":
                    from . import recovery
                    self._send_json(HTTPStatus.OK, recovery.process(*parts[2:5], body))
                    return
                if parts[5] == "recheck":
                    self._send_json(HTTPStatus.OK, recheck.process(*parts[2:5], body))
                    return
                node = review.decide(*parts[2:5], body.get("run_id"), body.get("action"),
                                     body.get("reason", ""))
                self._send_json(HTTPStatus.OK, {"status": node["status"], "decision": node["decision"]})
                return

            # POST /api/sessions/<session_id>/pin
            if (
                len(parts) == 4
                and parts[0] == "api"
                and parts[1] == "sessions"
                and parts[3] == "pin"
            ):
                pinned = body.get("pinned", None)
                updated = store.toggle_pin(parts[2], pinned=pinned)
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "session_id": updated["session_id"],
                        "pinned": updated["pinned"],
                    },
                )
                return

            # POST /api/sessions/<session_id>/rename
            if (
                len(parts) == 4
                and parts[0] == "api"
                and parts[1] == "sessions"
                and parts[3] == "rename"
            ):
                title = str(body.get("title") or "")
                updated = store.rename_session(parts[2], title)
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "session_id": updated["session_id"],
                        "title": updated["title"],
                        "custom_title": bool(updated.get("custom_title", True)),
                    },
                )
                return

            # POST /api/nodes/<session_id>/<canvas_id>/<node_id>/rerun
            if (
                len(parts) == 6
                and parts[0] == "api"
                and parts[1] == "nodes"
                and parts[5] == "rerun"
            ):
                timeout = body.get("timeout", None)
                if timeout is not None:
                    timeout = int(timeout)
                meta = runner.rerun_node(
                    parts[2], parts[3], parts[4], timeout=timeout, blocking=False
                )
                self._send_json(
                    HTTPStatus.ACCEPTED,
                    {
                        "ok": True,
                        "session_id": parts[2],
                        "canvas_id": parts[3],
                        "node_id": parts[4],
                        "status": meta.get("status", "running"),
                        "run_id": meta.get("run_id"),
                        "attempt": meta.get("attempt", 1),
                        "reason": meta.get("reason"),
                    },
                )
                return

            # POST /api/gc
            if path == "/api/gc":
                days = int(body.get("days", 30))
                max_canvases = int(body.get("max_canvases", 200))
                mode = str(body.get("mode", "prune_logs"))
                stats = store.gc(days=days, max_canvases=max_canvases, mode=mode)
                self._send_json(HTTPStatus.OK, stats)
                return

            # POST /api/shutdown
            if path == "/api/shutdown":
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "message": "server shutting down"},
                )
                srv = self.server

                def _delayed_shutdown() -> None:
                    time.sleep(0.15)
                    ev = getattr(srv, "shutdown_event", None)
                    if ev is not None:
                        ev.set()
                    srv.shutdown()

                threading.Thread(
                    target=_delayed_shutdown,
                    name="cli-mesh-shutdown",
                    daemon=True,
                ).start()
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Not found: {path}"})
        except FileNotFoundError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    def _handle_sse(self) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        ev_queue: "queue.Queue[str]" = queue.Queue()

        def _on_change(reason: str) -> None:
            ev_queue.put(reason)

        store.register_change_listener(_on_change)
        last_fp = store.get_fs_fingerprint()
        shutdown_event: Optional[threading.Event] = getattr(
            self.server, "shutdown_event", None
        )

        try:
            # Initial heartbeat so client immediately receives headers and confirms stream open
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()

            while True:
                if shutdown_event is not None and shutdown_event.is_set():
                    break
                reason: Optional[str] = None
                try:
                    reason = ev_queue.get(timeout=1.0)
                    # Drain queued bursts into a single update event
                    while not ev_queue.empty():
                        try:
                            reason = ev_queue.get_nowait()
                        except queue.Empty:
                            break
                except queue.Empty:
                    pass

                current_fp = store.get_fs_fingerprint()
                if current_fp != last_fp:
                    last_fp = current_fp
                    if reason is None:
                        reason = "fs_change"

                if reason is not None:
                    payload = json.dumps(
                        {"ts": round(time.time(), 3), "reason": reason},
                        ensure_ascii=False,
                    )
                    chunk = f"event: update\ndata: {payload}\n\n".encode("utf-8")
                else:
                    chunk = b": ping\n\n"

                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            store.unregister_change_listener(_on_change)


def create_server(host: str = "127.0.0.1", port: int = 3721) -> CliMeshHTTPServer:
    return CliMeshHTTPServer((host, port), CliMeshRequestHandler)


def _start_agy_sync_thread(
    shutdown_event: threading.Event, interval_sec: float = 3.0
) -> Optional[threading.Thread]:
    if os.environ.get("CLI_MESH_DISABLE_AGY_SYNC") == "1":
        return None

    def _run_once() -> None:
        try:
            store.reap_stale_running_nodes()
        except Exception:
            pass
        try:
            agy_sync.sync_antigravity_sessions()
        except Exception:
            pass
        try:
            codex_sync.sync_codex_sessions()
        except Exception:
            pass

    _run_once()

    def _loop() -> None:
        while not shutdown_event.wait(interval_sec):
            _run_once()

    t = threading.Thread(target=_loop, name="agy-sync-loop", daemon=True)
    t.start()
    return t


def serve_forever(host: str = "127.0.0.1", port: int = 3721) -> None:
    httpd = create_server(host=host, port=port)
    _start_agy_sync_thread(httpd.shutdown_event, interval_sec=3.0)
    print(
        f"CLI Mesh server listening on http://{host}:{port} (home: {store.get_home()})",
        flush=True,
    )
    try:
        httpd.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        httpd.shutdown_event.set()
        httpd.server_close()

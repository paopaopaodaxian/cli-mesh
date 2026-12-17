"""Tests for smart/recent session sorting, graceful HTTP shutdown, and macOS app launcher."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from core import server, store

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LAUNCH_SCRIPT = PROJECT_ROOT / "CLI Mesh.app" / "Contents" / "MacOS" / "launch"
INFO_PLIST = PROJECT_ROOT / "CLI Mesh.app" / "Contents" / "Info.plist"


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http_json(url: str, method: str = "GET", body: dict | None = None, timeout: float = 3.0):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _set_session_fields(session_id: str, **fields) -> None:
    sfile = store.get_home() / "sessions" / session_id / "session.json"
    data = json.loads(sfile.read_text(encoding="utf-8"))
    data.update(fields)
    sfile.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


class TestSortShutdownLauncher(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="climesh_sort_test_")
        self._old_home = os.environ.get("CLI_MESH_HOME")
        self._old_disable = os.environ.get("CLI_MESH_DISABLE_AGY_SYNC")
        os.environ["CLI_MESH_HOME"] = self._tmp.name
        os.environ["CLI_MESH_DISABLE_AGY_SYNC"] = "1"

    def tearDown(self) -> None:
        if self._old_home is None:
            os.environ.pop("CLI_MESH_HOME", None)
        else:
            os.environ["CLI_MESH_HOME"] = self._old_home
        if self._old_disable is None:
            os.environ.pop("CLI_MESH_DISABLE_AGY_SYNC", None)
        else:
            os.environ["CLI_MESH_DISABLE_AGY_SYNC"] = self._old_disable
        self._tmp.cleanup()

    def _seed_sorting_sessions(self) -> None:
        # 1. Oldest, pinned, done
        store.create_or_get_session("s_pinned_old", "Pinned Old", "Antigravity")
        c1 = store.create_canvas("s_pinned_old", "c1")
        store.create_node("s_pinned_old", c1["canvas_id"], cli="kimi", label="n1", status="done")
        _set_session_fields("s_pinned_old", pinned=True, updated_at="2026-12-10T01:00:00Z")

        # 2. Pinned, running, older than s_pinned_old? No, let's make it slightly older to prove pinned+running > pinned+done
        store.create_or_get_session("s_pinned_run", "Pinned Running", "Antigravity")
        c2 = store.create_canvas("s_pinned_run", "c2")
        store.create_node("s_pinned_run", c2["canvas_id"], cli="kimi", label="n2", status="running")
        _set_session_fields("s_pinned_run", pinned=True, updated_at="2026-12-09T01:00:00Z")

        # 3. Unpinned, running, middle timestamp
        store.create_or_get_session("s_run_mid", "Running Mid", "Codex")
        c3 = store.create_canvas("s_run_mid", "c3")
        store.create_node("s_run_mid", c3["canvas_id"], cli="codex", label="n3", status="running")
        _set_session_fields("s_run_mid", pinned=False, updated_at="2026-12-12T01:00:00Z")

        # 4. Unpinned, done, newest timestamp
        store.create_or_get_session("s_done_newest", "Done Newest", "Codex")
        c4 = store.create_canvas("s_done_newest", "c4")
        store.create_node("s_done_newest", c4["canvas_id"], cli="codex", label="n4", status="done")
        _set_session_fields("s_done_newest", pinned=False, updated_at="2026-12-16T10:00:00Z")

        # 5. Unpinned, done, older timestamp
        store.create_or_get_session("s_done_older", "Done Older", "Kimi")
        c5 = store.create_canvas("s_done_older", "c5")
        store.create_node("s_done_older", c5["canvas_id"], cli="kimi", label="n5", status="done")
        _set_session_fields("s_done_older", pinned=False, updated_at="2026-12-15T10:00:00Z")

    def test_store_list_sessions_smart_and_recent(self) -> None:
        self._seed_sorting_sessions()

        smart_ids = [s["session_id"] for s in store.list_sessions(sort_by="smart")]
        self.assertEqual(
            smart_ids,
            [
                "s_pinned_run",
                "s_pinned_old",
                "s_run_mid",
                "s_done_newest",
                "s_done_older",
            ],
        )

        # Default sort_by should equal smart
        default_ids = [s["session_id"] for s in store.list_sessions()]
        self.assertEqual(default_ids, smart_ids)

        recent_ids = [s["session_id"] for s in store.list_sessions(sort_by="recent")]
        self.assertEqual(
            recent_ids,
            [
                "s_done_newest",
                "s_done_older",
                "s_run_mid",
                "s_pinned_old",
                "s_pinned_run",
            ],
        )

    def test_api_sessions_sort_and_shutdown(self) -> None:
        self._seed_sorting_sessions()
        port = _find_free_port()
        httpd = server.create_server(host="127.0.0.1", port=port)
        t = threading.Thread(
            target=httpd.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True
        )
        t.start()
        base = f"http://127.0.0.1:{port}"
        try:
            # Verify default & sort=smart
            st, data_default = _http_json(f"{base}/api/sessions")
            self.assertEqual(st, 200)
            self.assertEqual(
                [s["session_id"] for s in data_default["sessions"]],
                ["s_pinned_run", "s_pinned_old", "s_run_mid", "s_done_newest", "s_done_older"],
            )

            st, data_smart = _http_json(f"{base}/api/sessions?sort=smart")
            self.assertEqual(st, 200)
            self.assertEqual(
                [s["session_id"] for s in data_smart["sessions"]],
                ["s_pinned_run", "s_pinned_old", "s_run_mid", "s_done_newest", "s_done_older"],
            )

            # Verify sort=recent
            st, data_recent = _http_json(f"{base}/api/sessions?sort=recent")
            self.assertEqual(st, 200)
            self.assertEqual(
                [s["session_id"] for s in data_recent["sessions"]],
                ["s_done_newest", "s_done_older", "s_run_mid", "s_pinned_old", "s_pinned_run"],
            )

            # Verify POST /api/shutdown returns 200 and gracefully stops server within 1s
            t0 = time.monotonic()
            st, shut_resp = _http_json(f"{base}/api/shutdown", method="POST", body={})
            self.assertEqual(st, 200)
            self.assertTrue(shut_resp.get("ok"))
            self.assertEqual(shut_resp.get("message"), "server shutting down")

            t.join(timeout=1.0)
            elapsed = time.monotonic() - t0
            self.assertFalse(t.is_alive(), "Server thread did not exit within 1s")
            self.assertLess(elapsed, 1.0)
            self.assertTrue(httpd.shutdown_event.is_set())
        finally:
            if t.is_alive():
                httpd.shutdown_event.set()
                httpd.shutdown()
                t.join(timeout=2.0)
            httpd.server_close()

    def test_macos_app_launcher_lifecycle(self) -> None:
        self.assertTrue(INFO_PLIST.exists(), "Info.plist missing")
        self.assertTrue(LAUNCH_SCRIPT.exists(), "launch script missing")
        self.assertTrue(os.access(LAUNCH_SCRIPT, os.X_OK), "launch script not executable")

        port = _find_free_port()
        env = os.environ.copy()
        env["CLI_MESH_PORT"] = str(port)
        env["CLI_MESH_NO_OPEN"] = "1"
        env["CLI_MESH_HOME"] = self._tmp.name
        env["CLI_MESH_DISABLE_AGY_SYNC"] = "1"

        base = f"http://127.0.0.1:{port}"
        pattern = f"cli_mesh.py serve --host 127.0.0.1 --port {port}"

        def _matching_pids() -> list[int]:
            res = subprocess.run(
                ["pgrep", "-f", pattern], capture_output=True, text=True
            )
            if res.returncode != 0:
                return []
            return [int(line.strip()) for line in res.stdout.splitlines() if line.strip().isdigit()]

        try:
            # 1) First launch starts server and passes health check
            r1 = subprocess.run(
                [str(LAUNCH_SCRIPT)], env=env, capture_output=True, text=True, timeout=15
            )
            self.assertEqual(r1.returncode, 0, f"First launch failed: {r1.stderr}")

            st, health = _http_json(f"{base}/api/health")
            self.assertEqual(st, 200)
            self.assertTrue(health.get("ok"))
            self.assertEqual(Path(health.get("home", "")).resolve(), Path(self._tmp.name).resolve())

            pids_after_first = _matching_pids()
            self.assertEqual(len(pids_after_first), 1, f"Expected 1 server process, got {pids_after_first}")

            # 2) Second launch detects running server and does not spawn a duplicate
            r2 = subprocess.run(
                [str(LAUNCH_SCRIPT)], env=env, capture_output=True, text=True, timeout=10
            )
            self.assertEqual(r2.returncode, 0, f"Second launch failed: {r2.stderr}")
            pids_after_second = _matching_pids()
            self.assertEqual(pids_after_second, pids_after_first)

            # 3) POST /api/shutdown cleanly exits the background server process
            st, shut = _http_json(f"{base}/api/shutdown", method="POST", body={})
            self.assertEqual(st, 200)
            self.assertTrue(shut.get("ok"))

            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if not _matching_pids():
                    break
                time.sleep(0.1)
            self.assertEqual(_matching_pids(), [], "Background server process did not exit after /api/shutdown")

            with self.assertRaises((urllib.error.URLError, ConnectionError, OSError)):
                _http_json(f"{base}/api/health", timeout=1.0)
        finally:
            # Cleanup any stray process if test failed early
            for pid in _matching_pids():
                try:
                    os.kill(pid, 15)
                except OSError:
                    pass


if __name__ == "__main__":
    unittest.main()

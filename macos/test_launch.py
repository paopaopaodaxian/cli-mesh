"""Run from the project root: python3 -m unittest discover -s macos."""
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from unittest import TestCase, mock, skipUnless

if __package__:
    from . import launch
else:
    import launch


class Launcher(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        settings = mock.patch.multiple(launch, HOME=self.home, PORT=54321,
                                       BASE="http://127.0.0.1:54321",
                                       TEST=False, WEB_ONLY=False, NO_OPEN=False)
        settings.start()
        self.addCleanup(settings.stop)
        self.health = dict(ok=True, version="0.0", code_mtime=-1, home=str(self.home))

    @mock.patch.object(launch, "start_server")
    @mock.patch.object(launch, "api")
    def test_unrelated_listener_and_incomplete_health_are_untouched(self, api, start):
        for health in ({}, dict(self.health, home="/other"), {"ok": True}):
            api.reset_mock()
            api.return_value = health
            with self.assertRaises(SystemExit):
                launch.ensure_server()
            api.assert_called_once_with("/api/health")
            start.assert_not_called()

    @mock.patch.object(launch, "start_server")
    @mock.patch.object(launch, "api")
    def test_busy_unknown_and_pending_reviews_veto_upgrade(self, api, start):
        row = dict(running_nodes=0, queued_nodes=0, review_nodes=0, status="done")
        for key in ("running_nodes", "queued_nodes", "review_nodes", "unknown", "missing"):
            sample = dict(row)
            if key == "unknown":
                sample["status"] = "unknown"
            elif key == "missing":
                del sample["running_nodes"]
            else:
                sample[key] = 1
            api.side_effect = [self.health, {"sessions": [sample]}]
            self.assertFalse(launch.ensure_server())
        api.side_effect = [self.health, {"sessions": [row]}, {"items": [{"pending": True}]}]
        self.assertFalse(launch.ensure_server())
        with (self.home / ".schedule.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            api.side_effect = [self.health]
            self.assertFalse(launch.ensure_server())
        self.assertFalse(any(call.args[0] == "/api/shutdown" for call in api.call_args_list))
        start.assert_not_called()

    @mock.patch.object(launch, "api")
    def test_old_unknown_needs_zero_work_counters_and_an_observation_time(self, api):
        row = dict(status="unknown", running_nodes=0, queued_nodes=0, review_nodes=0,
                   updated_at="2026-12-11T09:24:11Z")
        with mock.patch.object(launch.time, "time", return_value=1798761600):
            api.side_effect = [{"sessions": [row]}, {"items": []}]
            self.assertTrue(launch.idle())
            for extra in ({"updated_at": "2026-12-31T23:59:59Z"}, {"updated_at": "bad"},
                          {"running_nodes": 1}, {"review_nodes": 1}, {"queued_nodes": 1}):
                api.side_effect = [{"sessions": [dict(row, **extra)]}]
                self.assertFalse(launch.idle())

    @mock.patch.object(launch.time, "sleep")
    @mock.patch.object(launch, "start_server")
    @mock.patch.object(launch, "api")
    def test_upgrade_waits_for_graceful_shutdown_and_never_kills(self, api, start, sleep):
        idle = [self.health, {"sessions": []}, {"items": []}, self.health, {"ok": True}]
        api.side_effect = idle + [self.health] * 25
        self.assertFalse(launch.ensure_server())
        start.assert_not_called()
        api.side_effect = idle + [self.health, None]
        self.assertTrue(launch.ensure_server())
        self.assertIn(mock.call("/api/shutdown", post=True), api.call_args_list)
        start.assert_called_once_with()

    @mock.patch.object(launch, "ensure_server", return_value=True)
    @mock.patch.object(launch.subprocess, "run")
    @mock.patch.object(launch, "build", side_effect=FileNotFoundError("swiftc"))
    @mock.patch.object(launch.os, "execv")
    def test_no_open_web_single_instance_and_missing_swift(self, execute, build, run, server):
        with mock.patch.object(launch, "NO_OPEN", True):
            launch.main()
        with (self.home / ".hud-54321.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            launch.main()
        build.assert_not_called()
        run.assert_not_called()
        with mock.patch.object(launch, "WEB_ONLY", True):
            launch.main()
        run.assert_called_once_with(["/usr/bin/open", launch.BASE + "/"], check=True)
        with mock.patch.object(sys, "stderr"):
            launch.main()
        build.assert_called_once_with()
        run.assert_called_with(["/usr/bin/open", launch.BASE + "/hud"], check=True)
        execute.assert_not_called()


@skipUnless(sys.platform == "darwin" and subprocess.run(
    ["/usr/bin/xcode-select", "-p"], capture_output=True).returncode == 0, "macOS and Swift required")
class NativeHUD(TestCase):
    def test_hidden_webkit_native_bridge_and_cold_warm_start(self):
        # Direct HTTP server: no background sync thread or real user data.
        from core import server, store
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {
            "CLI_MESH_HOME": tmp, "CLI_MESH_DISABLE_AGY_SYNC": "1",
            "CLI_MESH_HUD_SELF_TEST": "1", "CLI_MESH_NO_OPEN": "0", "CLI_MESH_WEB_ONLY": "0",
        }):
            now = store.utc_now_iso()
            for n, agent in enumerate(("codex", "codex", "agy"), 1):
                thread = f"{n:08}-0000-4000-8000-000000000000"
                sid = agent + "_" + thread[:12]
                folder = Path(tmp) / "sessions" / sid
                node = folder / "canvases" / "turn_1" / "nodes" / "ds"
                node.mkdir(parents=True)
                activity = dict(thread=thread, started_at=now, updated_at=now, state="run")
                (folder / "session.json").write_text(json.dumps(dict(
                    session_id=sid, title="测试", initiator=agent, updated_at=now, controller_activity=activity)))
                (node / "meta.json").write_text(json.dumps(dict(
                    node_id="ds", cli="deepseek", status="running", started_at=now, updated_at=now, run_id="r1")))
            httpd = server.CliMeshHTTPServer(("127.0.0.1", 0), server.CliMeshRequestHandler)
            os.environ["CLI_MESH_PORT"] = str(httpd.server_port)
            worker = threading.Thread(target=httpd.serve_forever, daemon=True)
            worker.start()
            try:
                script = launch.ROOT / "CLI Mesh.app/Contents/MacOS/launch"
                cache = []
                for _ in range(2):
                    result = subprocess.run([script], timeout=120, capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("groups=3, children=3", result.stdout)
                    self.assertIn("home=hit, panel=hit, dock=both, wake=ready, blank=pass", result.stdout)
                    binaries = list((Path(tmp) / "cache/macos").glob("MeshHUD-*"))
                    self.assertEqual(len(binaries), 1)
                    cache.append(binaries[0].stat().st_mtime_ns)
                self.assertEqual(cache[0], cache[1])
            finally:
                httpd.shutdown_event.set()
                httpd.shutdown()
                httpd.server_close()
                worker.join(timeout=2)

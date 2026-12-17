"""Unit tests for the 4 engineering hardening features in CLI Mesh."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import codex_sync, mcp_server, runner, store


class HardeningTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name) / "mesh_home"
        self.workdir = Path(self._tmp.name) / "work"
        self.home.mkdir(parents=True, exist_ok=True)
        self.workdir.mkdir(parents=True, exist_ok=True)
        self._old_home = os.environ.get("CLI_MESH_HOME")
        os.environ["CLI_MESH_HOME"] = str(self.home)

    def tearDown(self) -> None:
        if self._old_home is None:
            os.environ.pop("CLI_MESH_HOME", None)
        else:
            os.environ["CLI_MESH_HOME"] = self._old_home
        self._tmp.cleanup()

    # ------------------------------------------------------------------
    # 1. Transparent view merge: raw UUID -> agy_<12>
    # ------------------------------------------------------------------
    def test_transparent_merge_raw_uuid_running_into_agy_session(self) -> None:
        raw_uuid = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
        agy_sid = f"agy_{raw_uuid[:12]}"

        # Main agy_<12> session has 1 done canvas/node
        store.create_or_get_session(
            session_id=agy_sid, title="主对话", initiator="Antigravity"
        )
        store.create_canvas(agy_sid, "主画布", canvas_id="cvs_main")
        store.create_node(
            agy_sid,
            "cvs_main",
            cli="Antigravity",
            label="主节点",
            status="done",
            node_id="n_main",
        )

        # Raw UUID session has 1 running canvas/node (not yet physically merged)
        store.create_or_get_session(
            session_id=raw_uuid, title="旧裸UUID", initiator="Antigravity"
        )
        store.create_canvas(raw_uuid, "运行中画布", canvas_id="cvs_raw_run")
        store.create_node(
            raw_uuid,
            "cvs_raw_run",
            cli="shell",
            label="运行中节点",
            prompt="echo rerun-ok",
            cwd=str(self.workdir),
            status="running",
            node_id="n_raw_run",
        )
        store.append_log(raw_uuid, "cvs_raw_run", "n_raw_run", "line-from-raw-uuid-running")

        # _find_raw_uuid_alias_dirs finds the raw UUID dir
        aliases = store._find_raw_uuid_alias_dirs(agy_sid)
        self.assertEqual([p.name for p in aliases], [raw_uuid])
        self.assertEqual(store._find_raw_uuid_alias_dirs("codex_1234567890ab"), [])

        # list_sessions returns ONLY 1 entry (agy_<12>) with aggregated running status
        sessions = store.list_sessions()
        self.assertEqual(len(sessions), 1)
        s0 = sessions[0]
        self.assertEqual(s0["session_id"], agy_sid)
        self.assertEqual(s0["status"], "running")
        self.assertEqual(s0["canvas_count"], 2)
        self.assertEqual(s0["total_nodes"], 2)
        self.assertEqual(s0["done_nodes"], 1)
        self.assertEqual(s0["running_nodes"], 1)
        self.assertEqual(s0["failed_nodes"], 0)

        # get_session_detail transparently includes canvases from both dirs
        detail = store.get_session_detail(agy_sid)
        canvas_ids = {c["canvas_id"] for c in detail["canvases"]}
        self.assertEqual(canvas_ids, {"cvs_main", "cvs_raw_run"})
        for c in detail["canvases"]:
            self.assertEqual(c["session_id"], agy_sid)
            for n in c["nodes"]:
                self.assertEqual(n["session_id"], agy_sid)

        # read_logs via agy_<12> transparently reads log from raw UUID alias dir
        log_res = store.read_logs(agy_sid, "cvs_raw_run", "n_raw_run")
        self.assertEqual(log_res["session_id"], agy_sid)
        self.assertIn("line-from-raw-uuid-running", log_res["log"])

        # rerun_node via agy_<12> transparently falls back to raw UUID alias dir
        with self.assertRaises(ValueError):
            runner.rerun_node(agy_sid, "cvs_raw_run", "n_raw_run", blocking=True)
        store.update_node(raw_uuid, "cvs_raw_run", "n_raw_run", status="failed")
        rerun_meta = runner.rerun_node(
            agy_sid, "cvs_raw_run", "n_raw_run", blocking=True
        )
        self.assertEqual(rerun_meta["status"], "done")
        self.assertEqual(rerun_meta["exit_code"], 0)
        log_after = store.read_logs(agy_sid, "cvs_raw_run", "n_raw_run")
        self.assertIn("rerun-ok", log_after["log"])

    # ------------------------------------------------------------------
    # 2. MCP server auto hot-reload on core/store.py or core/runner.py mtime change
    # ------------------------------------------------------------------
    def test_mcp_maybe_reload_core_on_mtime_change(self) -> None:
        # First sync baseline so no reload is needed
        mcp_server._CORE_MTIMES = mcp_server._snapshot_core_mtimes()
        with mock.patch.object(
            mcp_server.importlib, "reload", side_effect=lambda mod: mod
        ) as mock_reload:
            reloaded = mcp_server._maybe_reload_core()
            self.assertFalse(reloaded)
            self.assertEqual(mock_reload.call_count, 0)

            # Simulate mtime drift on store.py
            mcp_server._CORE_MTIMES["store"] -= 1000
            reloaded2 = mcp_server._maybe_reload_core()
            self.assertTrue(reloaded2)
            self.assertEqual(mock_reload.call_count, 2)
            # Subsequent call with unchanged mtimes should not reload again
            reloaded3 = mcp_server._maybe_reload_core()
            self.assertFalse(reloaded3)
            self.assertEqual(mock_reload.call_count, 2)

            # Also verify tools/call invokes _maybe_reload_core before executing
            mcp_server._CORE_MTIMES["runner"] -= 1000
            resp = mcp_server.handle_rpc_request(
                {
                    "jsonrpc": "2.0",
                    "id": 99,
                    "method": "tools/call",
                    "params": {
                        "name": "create_canvas",
                        "arguments": {
                            "session_id": "sess_reload_test",
                            "canvas_name": "热重载测试",
                        },
                    },
                }
            )
            self.assertIsNotNone(resp)
            self.assertFalse(resp["result"]["isError"])
            self.assertEqual(mock_reload.call_count, 4)

    # ------------------------------------------------------------------
    # 3. Running artifact conflict interception & allow_overlap override
    # ------------------------------------------------------------------
    def test_artifact_conflict_detection_and_allow_overlap(self) -> None:
        store.create_or_get_session("sess_a", title="A", initiator="Antigravity")
        store.create_canvas("sess_a", "画布A", canvas_id="cvs_a")
        target_rel = "src/app.py"
        target_abs = str((self.workdir / target_rel).resolve())

        # Create an active running node modifying src/app.py (relative path)
        store.create_node(
            "sess_a",
            "cvs_a",
            cli="kimi",
            label="任务A",
            cwd=str(self.workdir),
            status="running",
            node_id="node_running_a",
            artifacts=[target_rel],
        )

        # Another session/canvas checks conflict using absolute path
        conflicts = store.find_running_artifact_conflicts([target_abs], cwd="/tmp")
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["file"], target_abs)
        self.assertEqual(conflicts[0]["session_id"], "sess_a")
        self.assertEqual(conflicts[0]["canvas_id"], "cvs_a")
        self.assertEqual(conflicts[0]["node_id"], "node_running_a")
        self.assertEqual(conflicts[0]["cli"], "kimi")
        self.assertEqual(conflicts[0]["label"], "任务A")

        # Non-overlapping file has no conflict
        self.assertEqual(
            store.find_running_artifact_conflicts(["src/other.py"], cwd=str(self.workdir)),
            [],
        )

        # run_node rejects parallel modification when allow_overlap=False (default)
        store.create_or_get_session("sess_b", title="B", initiator="Antigravity")
        store.create_canvas("sess_b", "画布B", canvas_id="cvs_b")
        with self.assertRaises(ValueError) as ctx:
            runner.run_node(
                session_id="sess_b",
                canvas_id="cvs_b",
                cli="shell",
                label="冲突任务B",
                prompt="echo should-not-run",
                cwd=str(self.workdir),
                artifacts=[target_abs],
            )
        self.assertIn("node_running_a", str(ctx.exception))
        self.assertIn(target_abs, str(ctx.exception))

        # MCP dispatch_cli also returns isError=True on conflict
        mcp_err_resp = mcp_server.handle_rpc_request(
            {
                "jsonrpc": "2.0",
                "id": 101,
                "method": "tools/call",
                "params": {
                    "name": "dispatch_cli",
                    "arguments": {
                        "session_id": "sess_b",
                        "canvas_id": "cvs_b",
                        "cli": "shell",
                        "label": "MCP冲突任务",
                        "prompt": "echo nope",
                        "cwd": str(self.workdir),
                        "artifacts": [target_rel],
                    },
                },
            }
        )
        self.assertTrue(mcp_err_resp["result"]["isError"])
        self.assertIn("node_running_a", mcp_err_resp["result"]["content"][0]["text"])

        # Explicit allow_overlap=True succeeds (via runner and MCP)
        ok_node = runner.run_node(
            session_id="sess_b",
            canvas_id="cvs_b",
            cli="shell",
            label="放行任务B",
            prompt="mkdir -p src && echo allowed-run > src/app.py",
            cwd=str(self.workdir),
            artifacts=[target_abs],
            allow_overlap=True,
        )
        self.assertEqual(ok_node["status"], "done")
        self.assertEqual(ok_node["exit_code"], 0)

        mcp_ok_resp = mcp_server.handle_rpc_request(
            {
                "jsonrpc": "2.0",
                "id": 102,
                "method": "tools/call",
                "params": {
                    "name": "dispatch_cli",
                    "arguments": {
                        "session_id": "sess_b",
                        "canvas_id": "cvs_b",
                        "cli": "shell",
                        "label": "MCP放行任务",
                        "prompt": "echo mcp-allowed > src/app.py",
                        "cwd": str(self.workdir),
                        "artifacts": [target_rel],
                        "allow_overlap": True,
                    },
                },
            }
        )
        self.assertFalse(mcp_ok_resp["result"]["isError"])
        payload = json.loads(mcp_ok_resp["result"]["content"][0]["text"])
        self.assertEqual(payload["node"]["status"], "done")

    # ------------------------------------------------------------------
    # 4. Post-run artifact verification (real write vs unchanged / missing)
    # ------------------------------------------------------------------
    def test_artifact_verification_pass_and_fail(self) -> None:
        store.create_or_get_session("sess_art", title="产物核验", initiator="Antigravity")
        store.create_canvas("sess_art", "核验画布", canvas_id="cvs_art")

        # Case A: Real file created/updated -> all verified
        out_file = self.workdir / "created.txt"
        node_ok = runner.run_node(
            session_id="sess_art",
            canvas_id="cvs_art",
            cli="shell",
            label="真实写入",
            prompt=f"echo hello > {out_file}",
            cwd=str(self.workdir),
            artifacts=["created.txt"],
            node_id="node_art_ok",
        )
        self.assertEqual(node_ok["status"], "done")
        self.assertEqual(
            node_ok["artifact_check"],
            {"checked": 1, "verified": 1, "missing": [], "unchanged": []},
        )
        log_ok = store.read_logs("sess_art", "cvs_art", "node_art_ok")["log"]
        self.assertIn("[cli-mesh] 产物核验通过: 1/1 个文件已落盘更新", log_ok)

        # Case B: Fake green completion (one old unchanged file + one missing file)
        stale_file = self.workdir / "stale.txt"
        stale_file.write_text("old content", encoding="utf-8")
        old_ts = time.time() - 3600
        os.utime(stale_file, (old_ts, old_ts))

        node_warn = runner.run_node(
            session_id="sess_art",
            canvas_id="cvs_art",
            cli="shell",
            label="假完成检测",
            prompt="echo pretended-done",
            cwd=str(self.workdir),
            artifacts=["stale.txt", "does_not_exist.txt"],
            node_id="node_art_warn",
        )
        self.assertEqual(node_warn["status"], "failed")
        self.assertEqual(node_warn["exit_code"], 0)
        self.assertEqual(
            node_warn["artifact_check"],
            {
                "checked": 2,
                "verified": 0,
                "missing": ["does_not_exist.txt"],
                "unchanged": ["stale.txt"],
            },
        )
        log_warn = store.read_logs("sess_art", "cvs_art", "node_art_warn")["log"]
        self.assertIn(
            "[cli-mesh] 产物核验失败：缺少文件 does_not_exist.txt，内容未更新 stale.txt",
            log_warn,
        )

    # ------------------------------------------------------------------
    # 5. Reap stale running nodes (dead PID) & unlock artifact conflict
    # ------------------------------------------------------------------
    def test_reap_stale_running_nodes_and_unlock_conflict(self) -> None:
        store.create_or_get_session("sess_reap", title="僵尸节点", initiator="Antigravity")
        store.create_canvas("sess_reap", "回收画布", canvas_id="cvs_reap")

        # Obtain a guaranteed-dead PID by spawning and waiting for a trivial child
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        dead_pid = p.pid

        target_file = str((self.workdir / "locked.py").resolve())
        store.create_node(
            "sess_reap",
            "cvs_reap",
            cli="kimi",
            label="已死节点",
            cwd=str(self.workdir),
            status="running",
            node_id="node_dead",
            artifacts=[target_file],
        )
        store.update_node("sess_reap", "cvs_reap", "node_dead", pid=dead_pid)

        alive_file = str((self.workdir / "alive.py").resolve())
        store.create_node(
            "sess_reap",
            "cvs_reap",
            cli="kimi",
            label="存活节点",
            cwd=str(self.workdir),
            status="running",
            node_id="node_alive",
            artifacts=[alive_file],
        )
        store.update_node("sess_reap", "cvs_reap", "node_alive", pid=os.getpid())

        # Conflict check on dead node's file should auto-reap it and return no conflicts
        conflicts_dead = store.find_running_artifact_conflicts([target_file], cwd=str(self.workdir))
        self.assertEqual(conflicts_dead, [])

        dead_meta = store.get_node("sess_reap", "cvs_reap", "node_dead")
        self.assertEqual(dead_meta["status"], "failed")
        self.assertIsNone(dead_meta["pid"])
        self.assertTrue(dead_meta["ended_at"])
        dead_log = store.read_logs("sess_reap", "cvs_reap", "node_dead")["log"]
        self.assertIn(
            f"[cli-mesh] 检测到进程 (pid={dead_pid}) 已异常退出，已自动回收运行态",
            dead_log,
        )

        # Alive node must remain untouched and still block overlapping artifacts
        alive_meta = store.get_node("sess_reap", "cvs_reap", "node_alive")
        self.assertEqual(alive_meta["status"], "running")
        self.assertEqual(alive_meta["pid"], os.getpid())
        conflicts_alive = store.find_running_artifact_conflicts([alive_file], cwd=str(self.workdir))
        self.assertEqual(len(conflicts_alive), 1)
        self.assertEqual(conflicts_alive[0]["node_id"], "node_alive")

        # PermissionError from os.kill(pid, 0) means process is alive (different user) -> do not reap
        with mock.patch.object(os, "kill", side_effect=PermissionError("Operation not permitted")):
            reaped_perm = store.reap_stale_running_nodes()
        self.assertEqual(reaped_perm, 0)
        self.assertEqual(
            store.get_node("sess_reap", "cvs_reap", "node_alive")["status"],
            "running",
        )

        # Normal runner execution clears pid to None on completion
        done_node = runner.run_node(
            session_id="sess_reap",
            canvas_id="cvs_reap",
            cli="shell",
            label="正常完成",
            prompt="echo pid-clear",
            cwd=str(self.workdir),
            node_id="node_pid_clear",
        )
        self.assertEqual(done_node["status"], "done")
        self.assertIsNone(done_node.get("pid"))

    # ------------------------------------------------------------------
    # 6. Codex sync refreshes DB titles for MCP-only codex_* sessions
    # ------------------------------------------------------------------
    def test_codex_sync_refreshes_mcp_only_titles_and_preserves_custom_title(self) -> None:
        codex_root = Path(self._tmp.name) / "codex_home"
        codex_sessions = codex_root / "sessions"
        codex_sessions.mkdir(parents=True, exist_ok=True)
        codex_db = codex_root / "state_1.sqlite"

        conn = sqlite3.connect(codex_db)
        conn.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, title TEXT, updated_at INTEGER)")
        conn.execute(
            "INSERT INTO threads (id, title, updated_at) VALUES (?, ?, ?)",
            ("aaa111222333-4444-5555", "Codex 官方真标题A", 100),
        )
        conn.execute(
            "INSERT INTO threads (id, title, updated_at) VALUES (?, ?, ?)",
            ("bbb111222333-4444-5555", "Codex 官方真标题B", 200),
        )
        conn.commit()
        conn.close()

        # Pre-create two MCP-only codex_* sessions (no rollout files in codex_sessions)
        store.create_or_get_session("codex_aaa111222333", title="临时标题A", initiator="Codex")
        store.create_or_get_session("codex_bbb111222333", title="临时标题B", initiator="Codex")
        store.rename_session("codex_bbb111222333", "用户自定义标题")

        codex_sync.reset_cache()
        old_db = os.environ.get("CLI_MESH_CODEX_DB")
        os.environ["CLI_MESH_CODEX_DB"] = str(codex_db)
        try:
            stats = codex_sync.sync_codex_sessions(sessions_dir=codex_sessions)
        finally:
            if old_db is None:
                os.environ.pop("CLI_MESH_CODEX_DB", None)
            else:
                os.environ["CLI_MESH_CODEX_DB"] = old_db

        self.assertTrue(stats["changed"])
        s_a = store.get_session_detail("codex_aaa111222333")["session"]
        s_b = store.get_session_detail("codex_bbb111222333")["session"]
        self.assertEqual(s_a["title"], "Codex 官方真标题A")
        self.assertEqual(s_b["title"], "用户自定义标题")
        self.assertTrue(s_b["custom_title"])

    # ------------------------------------------------------------------
    # 7. store.lookup_client_title & MCP create_canvas 0-second real title
    # ------------------------------------------------------------------
    def test_lookup_client_title_and_mcp_create_canvas_zero_second_title(self) -> None:
        agy_db = Path(self._tmp.name) / "agy.db"
        conn = sqlite3.connect(agy_db)
        conn.execute(
            "CREATE TABLE conversation_summaries (conversation_id TEXT PRIMARY KEY, title TEXT)"
        )
        conn.execute(
            "INSERT INTO conversation_summaries (conversation_id, title) VALUES (?, ?)",
            ("11223344-5566-7788-99aa-bbccddeeff00", "Antigravity 官方真标题"),
        )
        conn.commit()
        conn.close()

        codex_db = Path(self._tmp.name) / "codex_lookup.sqlite"
        conn2 = sqlite3.connect(codex_db)
        conn2.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, title TEXT)")
        conn2.execute(
            "INSERT INTO threads (id, title) VALUES (?, ?)",
            ("ffeeddcc-bbaa-9988-7766-554433221100", "Codex 官方真标题"),
        )
        conn2.commit()
        conn2.close()

        old_agy_db = os.environ.get("CLI_MESH_AGY_DB")
        old_codex_db = os.environ.get("CLI_MESH_CODEX_DB")
        os.environ["CLI_MESH_AGY_DB"] = str(agy_db)
        os.environ["CLI_MESH_CODEX_DB"] = str(codex_db)
        try:
            self.assertEqual(
                store.lookup_client_title("agy_11223344-556"),
                "Antigravity 官方真标题",
            )
            self.assertEqual(
                store.lookup_client_title("codex_ffeeddcc-bba"),
                "Codex 官方真标题",
            )
            self.assertIsNone(store.lookup_client_title("agy_00000000-000"))

            resp = mcp_server.handle_rpc_request(
                {
                    "jsonrpc": "2.0",
                    "id": 201,
                    "method": "tools/call",
                    "params": {
                        "name": "create_canvas",
                        "arguments": {
                            "session_id": "agy_11223344-5566-7788-99aa-bbccddeeff00",
                            "title": "调用方占位标题",
                            "initiator": "Antigravity",
                            "canvas_name": "测试画布",
                        },
                    },
                }
            )
            self.assertFalse(resp["result"]["isError"])
            payload = json.loads(resp["result"]["content"][0]["text"])
            self.assertEqual(payload["session"]["session_id"], "agy_11223344-556")
            self.assertEqual(payload["session"]["title"], "Antigravity 官方真标题")

            # Fallback to caller title when DB has no match
            resp_fallback = mcp_server.handle_rpc_request(
                {
                    "jsonrpc": "2.0",
                    "id": 202,
                    "method": "tools/call",
                    "params": {
                        "name": "create_canvas",
                        "arguments": {
                            "session_id": "agy_deadbeef1234",
                            "title": "回退占位标题",
                            "initiator": "Antigravity",
                            "canvas_name": "回退画布",
                        },
                    },
                }
            )
            self.assertFalse(resp_fallback["result"]["isError"])
            payload_fb = json.loads(resp_fallback["result"]["content"][0]["text"])
            self.assertEqual(payload_fb["session"]["title"], "回退占位标题")
        finally:
            if old_agy_db is None:
                os.environ.pop("CLI_MESH_AGY_DB", None)
            else:
                os.environ["CLI_MESH_AGY_DB"] = old_agy_db
            if old_codex_db is None:
                os.environ.pop("CLI_MESH_CODEX_DB", None)
            else:
                os.environ["CLI_MESH_CODEX_DB"] = old_codex_db

    # ------------------------------------------------------------------
    # 8. web/index.html JS syntax check & artifact_check / SSE log refresh
    # ------------------------------------------------------------------
    def test_web_index_js_syntax_and_hardening_features(self) -> None:
        html_path = PROJECT_ROOT / "web" / "index.html"
        html = html_path.read_text(encoding="utf-8")
        scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, flags=re.DOTALL)
        self.assertTrue(scripts, "web/index.html should contain inline <script>")

        js_code = "\n".join(scripts)
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".js", encoding="utf-8", delete=False
        ) as fp:
            fp.write(js_code)
            tmp_js = Path(fp.name)
        try:
            res = subprocess.run(
                ["node", "--check", str(tmp_js)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                res.returncode,
                0,
                f"node --check failed:\nSTDOUT: {res.stdout}\nSTDERR: {res.stderr}",
            )
        finally:
            tmp_js.unlink(missing_ok=True)

        # Verify artifact_check UI rendering & SSE log auto-refresh logic exist
        self.assertIn("artifact_check", html)
        self.assertIn("artifactCheckBadge", html)
        self.assertIn("artifactCheckDetail", html)
        self.assertIn("产物已核验", html)
        self.assertIn("验收通过", html)
        self.assertIn("核验失败", html)
        self.assertIn("runHistorySelect", html)
        self.assertIn('reason === "log_appended"', html)
        self.assertIn("loadLogs({ silent: true })", html)
        self.assertIn("<= 40", html)

    def test_soft_timeout_extended_while_streaming_logs(self) -> None:
        store.create_or_get_session("sess_ext", "延期测试", "Antigravity")
        store.create_canvas("sess_ext", "画布 #1", canvas_id="cvs_ext")
        node = runner.run_node(
            session_id="sess_ext",
            canvas_id="cvs_ext",
            cli="shell",
            label="持续输出不应被软超时误杀",
            prompt="for i in 1 2 3 4 5 6; do echo tick-$i; sleep 0.35; done",
            cwd=str(self.workdir),
            timeout=1,
            idle_timeout=5,
            node_id="node_streaming",
        )
        self.assertEqual(node["status"], "done")
        self.assertEqual(node["exit_code"], 0)
        log_text = store.read_logs("sess_ext", "cvs_ext", "node_streaming")["log"]
        self.assertIn("tick-6", log_text)
        self.assertIn("自动延期不中断", log_text)


if __name__ == "__main__":
    unittest.main()

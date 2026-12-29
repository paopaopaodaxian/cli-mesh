import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import runner, server, store


class CliMeshE2ETests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.old_home = os.environ.get("CLI_MESH_HOME")
        os.environ["CLI_MESH_HOME"] = self._tmpdir.name

    def tearDown(self):
        if self.old_home is None:
            os.environ.pop("CLI_MESH_HOME", None)
        else:
            os.environ["CLI_MESH_HOME"] = self.old_home
        self._tmpdir.cleanup()

    def test_multi_canvas_and_dag_layers(self):
        s = store.create_or_get_session("sess_test", "多画布测试对话", "Antigravity")
        c1 = store.create_canvas(s["session_id"], "画布 #1 · 后端")
        c2 = store.create_canvas(s["session_id"], "画布 #2 · 前端")

        n0 = store.create_node(
            s["session_id"], c1["canvas_id"], [], "Antigravity", "总控拆解", "拆解任务", "", "/tmp", status="done"
        )
        self.assertEqual(n0["layer"], 0)

        n1 = runner.run_node(
            session_id=s["session_id"],
            canvas_id=c1["canvas_id"],
            parent_ids=[n0["node_id"]],
            cli="shell",
            label="执行 Shell 分片",
            prompt="echo hello-mesh && echo err-line >&2",
            cwd=str(PROJECT_ROOT),
        )
        self.assertEqual(n1["status"], "done")
        self.assertEqual(n1["layer"], 1)
        self.assertEqual(n1["exit_code"], 0)

        n2 = store.create_node(
            s["session_id"],
            c1["canvas_id"],
            [n0["node_id"], n1["node_id"]],
            "Antigravity",
            "收敛终验",
            "合并结果",
            "",
            "/tmp",
            status="done",
        )
        self.assertEqual(n2["layer"], 2)

        detail = store.get_session_detail(s["session_id"])
        self.assertEqual(len(detail["canvases"]), 2)
        self.assertEqual({c["canvas_id"] for c in detail["canvases"]}, {c1["canvas_id"], c2["canvas_id"]})

        logs = store.read_logs(s["session_id"], c1["canvas_id"], n1["node_id"])
        joined = "\n".join(logs["lines"])
        self.assertIn("hello-mesh", joined)
        self.assertIn("err-line", joined)

    def test_log_truncation_over_2mb(self):
        s = store.create_or_get_session("sess_trunc", "大日志截断测试", "Antigravity")
        c = store.create_canvas(s["session_id"], "画布 #1")
        n = store.create_node(s["session_id"], c["canvas_id"], [], "shell", "大日志节点", "yes", "", "/tmp", status="running")

        # 写入约 2.3MB 日志（每行 1KB，共 2300 行）
        chunk = "x" * 1024
        for i in range(2300):
            store.append_log(s["session_id"], c["canvas_id"], n["node_id"], f"line-{i:04d}-{chunk}")

        logs = store.read_logs(s["session_id"], c["canvas_id"], n["node_id"])
        self.assertTrue(logs["log_truncated"])
        self.assertTrue(any("已自动截断" in line for line in logs["lines"]))
        self.assertLess(logs["log_bytes"], 2 * 1024 * 1024)

    def test_pin_and_gc_modes(self):
        # 置顶对话（应被跳过）
        s_pin = store.create_or_get_session("sess_pinned", "置顶对话", "Antigravity")
        store.toggle_pin(s_pin["session_id"], True)
        c_pin = store.create_canvas(s_pin["session_id"], "置顶画布")
        n_pin = store.create_node(s_pin["session_id"], c_pin["canvas_id"], [], "shell", "保留节点", "echo ok", "", "/tmp", status="done")
        store.append_log(s_pin["session_id"], c_pin["canvas_id"], n_pin["node_id"], "keep-me")

        # 普通过期对话
        s_old = store.create_or_get_session("sess_old", "待回收对话", "Codex")
        c_old = store.create_canvas(s_old["session_id"], "旧画布")
        n_old = store.create_node(s_old["session_id"], c_old["canvas_id"], [], "shell", "旧节点", "echo old", "", "/tmp", status="done")
        store.append_log(s_old["session_id"], c_old["canvas_id"], n_old["node_id"], "old-log-line")

        # prune_logs (days=0 立即触发清理，置顶的应保留)
        res1 = store.gc(days=0, max_canvases=0, mode="prune_logs")
        self.assertGreaterEqual(res1["affected_nodes"], 1)
        self.assertGreaterEqual(res1["skipped_pinned"], 1)
        old_logs = store.read_logs(s_old["session_id"], c_old["canvas_id"], n_old["node_id"])
        self.assertTrue(old_logs["log_pruned"])
        self.assertEqual(old_logs["lines"], [])
        pin_logs = store.read_logs(s_pin["session_id"], c_pin["canvas_id"], n_pin["node_id"])
        self.assertEqual(pin_logs["lines"], ["keep-me"])

        # delete_all (删除未置顶的旧画布和空对话，置顶对话仍在)
        res2 = store.gc(days=0, max_canvases=0, mode="delete_all")
        self.assertGreaterEqual(res2["affected_canvases"], 1)
        remaining = [item["session_id"] for item in store.list_sessions()]
        self.assertIn("sess_pinned", remaining)
        self.assertNotIn("sess_old", remaining)

    def test_http_api_and_frontend_serving(self):
        s = store.create_or_get_session("sess_http", "HTTP 联调", "Antigravity")
        c = store.create_canvas(s["session_id"], "画布 #1")
        n = runner.run_node(
            session_id=s["session_id"],
            canvas_id=c["canvas_id"],
            parent_ids=[],
            cli="shell",
            label="打招呼",
            prompt="echo api-ok",
            cwd=str(PROJECT_ROOT),
        )

        httpd = server.create_server("127.0.0.1", 0)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{port}"
            with urllib.request.urlopen(f"{base}/") as resp:
                html = resp.read().decode("utf-8")
                self.assertEqual(resp.status, 200)
                self.assertIn("CLI Mesh", html)

            with urllib.request.urlopen(f"{base}/api/sessions") as resp:
                data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(len(data["sessions"]), 1)

            with urllib.request.urlopen(f"{base}/api/nodes/{s['session_id']}/{c['canvas_id']}/{n['node_id']}/logs") as resp:
                log_data = json.loads(resp.read().decode("utf-8"))
                self.assertIn("api-ok", "\n".join(log_data["lines"]))

            # 测试异步重跑接口
            req = urllib.request.Request(
                f"{base}/api/nodes/{s['session_id']}/{c['canvas_id']}/{n['node_id']}/rerun",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req) as resp:
                self.assertEqual(resp.status, 202)
            time.sleep(0.4)
            with urllib.request.urlopen(f"{base}/api/sessions/{s['session_id']}") as resp:
                detail = json.loads(resp.read().decode("utf-8"))
                node = detail["canvases"][0]["nodes"][0]
                self.assertEqual(node["status"], "done")
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_mcp_stdio_protocol(self):
        proc = subprocess.Popen(
            [sys.executable, str(PROJECT_ROOT / "cli_mesh.py"), "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=os.environ.copy(),
        )
        try:
            def rpc(payload):
                proc.stdin.write(json.dumps(payload) + "\n")
                proc.stdin.flush()
                line = proc.stdout.readline()
                return json.loads(line)

            r1 = rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            self.assertIn("result", r1)

            r2 = rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            names = [t["name"] for t in r2["result"]["tools"]]
            self.assertEqual(set(names), {"create_canvas", "dispatch_batch", "dispatch_cli", "get_canvas_status", "get_node_runs", "recheck_artifacts", "recover_tasks", "wait_for_tasks"})

            r3 = rpc({
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "create_canvas",
                    "arguments": {"session_id": "mcp_s1", "title": "MCP 测试", "initiator": "Antigravity", "name": "画布 #1"},
                },
            })
            self.assertIn("result", r3)
        finally:
            proc.terminate()
            proc.wait(timeout=3)
            for pipe in (proc.stdin, proc.stdout, proc.stderr):
                pipe.close()


if __name__ == "__main__":
    unittest.main()

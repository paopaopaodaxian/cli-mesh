import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from core import control, mcp_server, store


class TaskWaitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "mesh"
        env = mock.patch.dict(os.environ, CLI_MESH_HOME=str(self.home),
                              CLI_MESH_KIMI_SESSIONS=str(self.root / "kimi"),
                              CLI_MESH_CODEX_DB=str(self.root / "empty.db"),
                              CLI_MESH_AGY_DB=str(self.root / "empty-agy.db"))
        env.start()
        self.addCleanup(env.stop)
        self.key = dict(session_id="s", canvas_id="c")
        store.create_or_get_session("s", "test", "codex")
        store.create_canvas("s", "demo", canvas_id="c")

    def node(self, nid, **kw):
        return store.create_node("s", "c", node_id=nid, **kw)

    def wait(self, ids, timeout=2):
        return control.wait_for_tasks(dict(self.key, node_ids=ids,
                                           timeout_seconds=timeout))

    def pairs(self, data):
        return sorted((n["node_id"], n["status"]) for n in data["nodes"])

    def test_completed_batch_ignores_unrelated_tasks(self):
        self.node("a", status="done")
        self.node("b", status="done")
        self.node("busy", status="running")
        self.node("broken", status="failed")
        self.node("pending", status="review")
        data = self.wait(["a", "b"])
        self.assertEqual(data["event"], "completed")
        self.assertEqual(self.pairs(data), [("a", "done"), ("b", "done")])

    def test_parallel_failure_returns_with_remaining_results(self):
        self.node("a", status="running")
        self.node("b", status="running")
        errors = []

        def fail_a():
            try:
                time.sleep(.1)
                store.update_node("s", "c", "a", status="failed")
                time.sleep(.15)
                store.update_node("s", "c", "b", status="done")
            except BaseException as exc:
                errors.append(exc)

        worker = threading.Thread(target=fail_a, daemon=True)
        worker.start()
        try:
            data = self.wait(["a", "b"])
        finally:
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(data["event"], "attention")
        self.assertEqual(dict(self.pairs(data)).get("a"), "failed")
        self.assertEqual(dict(self.pairs(data)).get("b"), "done")
        self.assertEqual(data["acceptance"]["status"], {"failed": 1, "done": 1})

        self.node("blocked", status="blocked")
        data = self.wait(["blocked"])
        self.assertEqual(data["event"], "attention")
        self.assertEqual(dict(self.pairs(data)).get("blocked"), "blocked")

    def test_review_on_self_or_parent_returns_attention_with_upstream(self):
        self.node("parent", status="review")
        self.node("child", status="queued", parent_ids=["parent"])
        data = self.wait(["child"])
        self.assertEqual(data["event"], "attention")
        by_id = dict(self.pairs(data))
        self.assertEqual(by_id.get("parent"), "review")

        self.node("self_review", status="review")
        data = self.wait(["self_review"])
        self.assertEqual(data["event"], "attention")
        self.assertEqual(self.pairs(data), [("self_review", "review")])

    def test_waits_for_all_logs_and_completions_then_times_out(self):
        self.node("a", status="running")
        self.node("b", status="running")
        errors = []

        def finish_later():
            try:
                time.sleep(.1)
                store.append_log("s", "c", "a", "working")
                time.sleep(.1)
                store.update_node("s", "c", "a", status="done")
                time.sleep(.05)
                store.append_log("s", "c", "b", "working")
                time.sleep(.45)
                store.update_node("s", "c", "b", status="done")
            except BaseException as exc:
                errors.append(exc)

        worker = threading.Thread(target=finish_later, daemon=True)
        started = time.monotonic()
        worker.start()
        try:
            data = self.wait(["a", "b"])
            elapsed = time.monotonic() - started
        finally:
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertGreaterEqual(elapsed, .4)
        self.assertEqual(data["event"], "completed")
        self.assertEqual(self.pairs(data), [("a", "done"), ("b", "done")])

        self.node("slow", status="running")
        data = self.wait(["slow"], timeout=1)
        self.assertEqual(data["event"], "timeout")
        self.assertEqual(self.pairs(data), [("slow", "running")])

    def test_batch_receipt_separates_evidence_and_excludes_raw_context(self):
        for prefix in ("agy", "codex"):
            key = (prefix + "_sample", "main")
            store.create_or_get_session(key[0], prefix, prefix)
            store.create_canvas(key[0], "batch", canvas_id=key[1])
            for nid in ("a", "b"):
                store.create_node(*key, node_id=nid, cli="deepseek", prompt="SECRET", status="done")
            store.update_node(*key, "a", verification="passed", artifacts=["x"], verify_cmd="SECRET",
                              artifact_check={"checked":1, "verified":1}, verify_exit_code=0,
                              handoff={"summary":"ok", "changed_files":["x"], "open_risks":[],
                                       "self_test":{"status":"passed","detail":"two tests"}})
            store.update_node(*key, "b", verification="not_requested",
                              handoff={"summary":"legacy", "open_risks":["manual check"]})
            args = dict(session_id=key[0], canvas_id=key[1], node_ids=["a","b","a"])
            with mock.patch.object(store, "_read_tail_lines", side_effect=AssertionError("log read")):
                data = mcp_server._handle_tool_call("wait_for_tasks", args)
            self.assertNotIn("SECRET", json.dumps(data))
            receipt = data["acceptance"]
            self.assertEqual(receipt["requested"], 2)
            self.assertEqual(receipt["next"], "final_review")
            self.assertEqual(receipt["self_test"], {"passed":1, "missing":1})
            self.assertEqual(receipt["commands"], {"passed":1})
            self.assertEqual(receipt["artifacts"]["verified"], 1)
            self.assertEqual(receipt["focus"], [{"node_id":"b", "reasons":[
                "self_test_missing", "unverified", "open_risks"]}])
            self.assertEqual(data["nodes"][0]["changed_files"], ["x"])
            self.assertEqual(data["nodes"][1]["open_risks"], ["manual check"])

    def test_argument_validation(self):
        self.node("a", status="done")
        base = dict(self.key, node_ids=["a"], timeout_seconds=2)
        bad_args = (
            {"session_id": "s", "canvas_id": "c", "timeout_seconds": 2},
            dict(base, node_ids=[]),
            dict(base, node_ids=["missing"]),
            dict(base, timeout_seconds=0),
            dict(base, timeout_seconds=7201),
        )
        for args in bad_args:
            with self.subTest(args=args):
                with self.assertRaises((ValueError, FileNotFoundError)):
                    control.wait_for_tasks(dict(args))
        for timeout in (1, 7200):
            data = control.wait_for_tasks(dict(base, timeout_seconds=timeout))
            self.assertEqual(data["event"], "completed")


    def test_progress_query_can_switch_to_event_wait(self):
        self.node("a", status="running")
        self.node("b", status="queued")
        self.node("other", status="running")
        args = dict(self.key, node_ids=["a","b"], view="result")
        get = lambda: mcp_server._handle_tool_call("get_canvas_status", args)
        hint = get()["next_wait"]
        self.assertEqual(set(hint["arguments"]["node_ids"]), {"a","b"})
        for nid in ("a", "b"):
            store.update_node("s", "c", nid, status="done")
        self.assertNotIn("next_wait", get())
        result = mcp_server._handle_tool_call(hint["tool"], hint["arguments"])
        self.assertEqual(result["event"], "completed")

    def test_cached_tool_list_uses_same_batch_wait(self):
        self.node("a", status="done")
        call = mcp_server._handle_tool_call
        args = dict(self.key, node_ids=["a"])
        expected = call("wait_for_tasks", dict(args, timeout_seconds=7200))
        long_wait = dict(args, wait_seconds=7200)
        self.assertEqual(call("get_canvas_status", long_wait), expected)
        self.assertIn("canvas", call("get_canvas_status", dict(args, wait_seconds=60)))
        for invalid in (dict(long_wait, node_ids=[]), dict(long_wait, since="r"),
                        dict(long_wait, view="full"), dict(long_wait, wait_seconds=7201)):
            with self.assertRaises(ValueError):
                call("get_canvas_status", invalid)

    def test_tool_refresh_announced_once_per_changed_catalogue(self):
        send = mock.Mock()
        with mock.patch.object(mcp_server, "_send_rpc", send), \
                mock.patch.object(mcp_server, "_catalogue", mcp_server.TOOLS[:-1]):
            mcp_server._announce_catalogue()
            mcp_server._announce_catalogue()
            send.assert_called_once_with({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})

    def test_stdio_parallel_wait_ping_cancel_and_wake(self):
        self.node("a", status="running")
        script = Path(__file__).resolve().parents[1] / "cli_mesh.py"
        args = dict(self.key, node_ids=["a"], timeout_seconds=4)
        params = {"name":"wait_for_tasks", "arguments":args}
        with subprocess.Popen([sys.executable, str(script), "mcp"], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True) as proc:
            def send(method, params, rid=None):
                data = {"jsonrpc":"2.0", "method":method, "params":params}
                if rid is not None:
                    data["id"] = rid
                proc.stdin.write(json.dumps(data)+"\n")
                proc.stdin.flush()
            try:
                send("tools/call", params, 1)
                send("tools/call", {"name": "get_canvas_status", "arguments": dict(
                    self.key, node_ids=["a"], wait_seconds=61)}, 2)
                send("notifications/cancelled", {"requestId":1})
                send("ping", {}, 3)
                self.assertEqual(json.loads(proc.stdout.readline())["id"], 3)
                self.assertEqual(store.get_node("s","c","a")["status"], "running")
                store.update_node("s","c","a", status="done")
                ready = json.loads(proc.stdout.readline())
                self.assertEqual(ready["id"], 2)
                data = json.loads(ready["result"]["content"][0]["text"])
                self.assertEqual(data["event"], "completed")
                proc.stdin.close()
                proc.wait(timeout=3)
                self.assertEqual(proc.stdout.read(), "")
            finally:
                if proc.poll() is None:
                    proc.terminate()


if __name__ == "__main__":
    unittest.main()

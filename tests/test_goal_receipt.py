"""0.12 integration checks, offline with isolated controller directories."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import handoff, mcp_server, store


class GoalReceiptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, CLI_MESH_HOME=str(self.root / "data"),
                         CLI_MESH_MAX_CONCURRENT="8",
                         CLI_MESH_ADAPTERS=str(self.root / "adapters.json"))
        env.start()
        self.addCleanup(env.stop)
        self.call = mcp_server._handle_tool_call

    def test_eight_parallel_goals_and_one_join(self):
        # Each model waits for all eight to enter before it can produce any output.
        script = self.root / "model.py"
        script.write_text("""import json, os, sys, time
from pathlib import Path
node = os.environ["CLI_MESH_NODE_ID"]
assert "定位" in sys.argv[1] and "复测" in sys.argv[1]
Path(node + ".started").touch()
deadline = time.monotonic() + 8
while len(list(Path(".").glob("*.started"))) < 8:
    if time.monotonic() >= deadline:
        sys.exit(5)
    time.sleep(.02)
Path(node + ".out").write_text("ok")
Path(os.environ["CLI_MESH_RESULT"]).write_text(json.dumps(dict(
    changes="更新 " + node, requirement_ids=["REQ-" + node], summary="old summary",
    self_test=dict(status="passed",detail="checked"), changed_files=["forged"],
    verification="forged")))
""")
        (self.root / "adapters.json").write_text(json.dumps({
            "deepseek": {"cmd": [sys.executable, str(script), "{prompt}"]}}))
        key = dict(session_id="codex_demo", canvas_id="main")
        store.create_or_get_session(key["session_id"], "Demo", "codex")
        store.create_canvas(key["session_id"], "Demo", canvas_id="main")
        ids = [f"P{i}" for i in range(8)]
        tasks = [dict(node_id=n, label=n, prompt="交付", steps=["定位", "修改", "复测"],
                      artifacts=[n + ".out"], verify_cmd=f"grep -qx ok {n}.out") for n in ids]
        tasks.insert(0, dict(node_id="join", label="join", parent_ids=ids, cli="shell",
                             prompt=":", verify_cmd="test $(ls *.out | wc -l) -eq 8"))
        result = self.call("dispatch_batch", dict(key, tasks=tasks, cli="deepseek", cwd=str(self.root)))
        self.assertTrue(result["ok"], result["errors"])
        args = dict(key, node_ids=result["node_ids"], timeout_seconds=20)
        delta = self.call("wait_for_tasks", args)
        self.assertEqual(delta["event"], "completed", delta)
        self.assertEqual(delta["acceptance"]["commands"], {"passed": 9})
        self.assertEqual(delta["acceptance"]["focus"], [])
        self.assertEqual(delta, self.call("wait_for_tasks", dict(args, receipt="delta")))
        for mode in ("compact", "full"):
            other = self.call("wait_for_tasks", dict(args, receipt=mode))
            self.assertEqual(delta["acceptance"], other["acceptance"])
        for row in delta["nodes"][:-1]:
            n = row["node_id"]
            self.assertEqual(row["changes"], "更新 " + n)
            self.assertEqual(row["requirement_ids"], ["REQ-" + n])
            self.assertEqual(row["changed_files"], [n + ".out"])
            self.assertEqual(row["verification"], "passed")
            self.assertNotIn("summary", row)

    def test_claims_are_bounded_and_cannot_override_results(self):
        report = dict(changes="x" * 500, requirement_ids=["REQ-1", "REQ-1", None,
                      "malformed\ntext"] + [f"REQ-{n}" for n in range(50)],
                      status="done", verification="passed", changed_files=["bad"])
        result = handoff.build({"cli":"deepseek"}, {"status":"failed"}, None, [],
                               report=(report, []))
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["requirement_ids"]), 32)
        self.assertEqual(len(set(result["requirement_ids"])), 32)
        self.assertEqual(result["status"], "failed")
        self.assertIsNone(result["verification"])
        self.assertEqual(result["changed_files"], [])

"""MCP dispatch_batch goal steps acceptance checks."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import mcp_server, store


class GoalStepsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.cwd = root / "work"
        self.cwd.mkdir()
        self.calls = root / "calls.jsonl"
        script = root / "fake_model.py"
        script.write_text("import json, sys\n"
            f"open({str(self.calls)!r}, 'a', encoding='utf-8').write("
            "json.dumps(sys.argv[1:], ensure_ascii=False) + '\\n')\n", encoding="utf-8")
        spec = {"cmd": [sys.executable, str(script), "{prompt}"]}
        adapters = root / "adapters.json"
        adapters.write_text(json.dumps({"deepseek": spec, "kimi": spec}), encoding="utf-8")
        env = patch.dict(os.environ, CLI_MESH_HOME=str(root / "data"),
                         CLI_MESH_ADAPTERS=str(adapters), CLI_MESH_MAX_CONCURRENT="2")
        env.start()
        self.addCleanup(env.stop)
        store.create_or_get_session("s", "Demo", "shell")
        store.create_canvas("s", "DAG", canvas_id="c")
        self.base = dict(session_id="s", canvas_id="c", cwd=str(self.cwd))

    def call(self, tasks, **kw):
        return mcp_server._handle_tool_call("dispatch_batch", dict(self.base, tasks=tasks, **kw))

    def wait(self, node_ids, timeout=15):
        mcp_server._handle_tool_call("wait_for_tasks", dict(
            session_id="s", canvas_id="c", node_ids=node_ids, timeout_seconds=timeout))
        return {n: store.get_node("s", "c", n) for n in node_ids}

    def recorded(self):
        if not self.calls.exists():
            return []
        return [json.loads(l) for l in self.calls.read_text(encoding="utf-8").splitlines()]

    def canvas_nodes(self):
        data = mcp_server._handle_tool_call("get_canvas_status", {"session_id": "s", "canvas_id": "c"})
        return [n["node_id"] for n in data["canvas"]["nodes"]]

    def test_steps_compile_into_one_auto_model_call(self):
        task = {"node_id": "goal", "label": "goal", "prompt": "完成目标",
                "steps": ["先检查输入", "再生成结果"]}
        result = self.call([task])
        self.assertTrue(result["ok"])
        self.assertEqual(result["errors"], [])
        self.assertEqual((result["node_ids"], result["submitted"], result["reused"]),
                         (["goal"], ["goal"], []))
        state = self.wait(["goal"])["goal"]
        self.assertEqual(state["status"], "done", state.get("reason"))
        self.assertEqual((state.get("requested_cli"), state.get("cli")), ("auto", "deepseek"))
        self.assertEqual(self.canvas_nodes(), ["goal"])
        calls = self.recorded()
        self.assertEqual(len(calls), 1)
        prompt = calls[0][0]
        self.assertIn("完成目标", prompt)
        self.assertLess(prompt.index("先检查输入"), prompt.index("再生成结果"))

    def test_resend_same_steps_reuses_and_changed_steps_rejected(self):
        task = {"node_id": "goal", "label": "goal", "prompt": "完成目标",
                "steps": ["第一步", "第二步"]}
        self.assertTrue(self.call([task])["ok"])
        self.assertEqual(self.wait(["goal"])["goal"]["status"], "done")
        before = store.get_node("s", "c", "goal")
        again = self.call([dict(task)])
        self.assertEqual((again["ok"], again["reused"], again["submitted"]), (True, ["goal"], []))
        with self.assertRaises(ValueError):
            self.call([dict(task, steps=["第一步", "改过的第二步"])])
        after = store.get_node("s", "c", "goal")
        self.assertEqual((after["run_id"], after.get("attempt")), (before["run_id"], before.get("attempt")))
        calls = self.recorded()
        self.assertEqual(len(calls), 1)
        self.assertIn("第二步", calls[0][0])
        self.assertNotIn("改过的第二步", calls[0][0])
        self.assertEqual(self.canvas_nodes(), ["goal"])

    def test_invalid_or_shell_steps_reject_whole_batch(self):
        cases = [("empty_list", {"steps": []}), ("empty_step", {"steps": [""]}),
                 ("blank_step", {"steps": ["ok", "  "]}), ("non_string", {"steps": [1]}),
                 ("none_step", {"steps": ["ok", None]}), ("not_list", {"steps": "not-list"}),
                 ("shell_steps", {"cli": "shell", "steps": ["第一步"]})]
        for name, extra in cases:
            with self.subTest(case=name):
                bad = dict(node_id="bad", label="bad", prompt="完成目标", **extra)
                canary = {"node_id": "canary", "label": "canary", "prompt": f"touch ran_{name}"}
                with self.assertRaises(ValueError):
                    self.call([canary, bad])
                self.assertEqual(self.canvas_nodes(), [])
                self.assertFalse((self.cwd / f"ran_{name}").exists())
        self.assertEqual(self.recorded(), [])


if __name__ == "__main__":
    unittest.main()

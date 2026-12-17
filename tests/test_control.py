import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock


from core import mcp_server


class ControlTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name) / "work"
        self.cwd.mkdir()
        env = mock.patch.dict(
            os.environ, {"CLI_MESH_HOME": str(Path(tmp.name) / "home")}
        )
        env.start()
        self.addCleanup(env.stop)

    def test_mcp_controls(self):
        call = mcp_server._handle_tool_call
        raw = "01234567-89ab-cdef-0123-456789abcdef"
        for initiator in ("codex", "agy"):
            with self.subTest(initiator=initiator):
                made = call("create_canvas", {
                    "session_id": raw, "initiator": initiator,
                    "canvas_name": "Control", "canvas_id": "c",
                })
                sid = f"{initiator}_{raw[:12]}"
                self.assertEqual(made["session"]["session_id"], sid)
                args = {"session_id": sid, "canvas_id": "c"}
                prompt = "printf 'first\\nsecond\\n'"
                node = call("dispatch_cli", dict(
                    args, cli="shell", label="job", prompt=prompt, cwd=str(self.cwd)
                ))["node"]
                self.assertTrue({"node_id", "run_id", "status"} <= node.keys())
                self.assertFalse({"prompt", "command", "cwd", "inputs"} & node.keys())
                self.assertEqual(node["status"], "done")
                status = call("get_canvas_status", args)
                self.assertIn("revision", status)
                brief = status["canvas"]["nodes"][0]
                for key in ("prompt", "inputs", "log_tail"):
                    self.assertNotIn(key, brief)
                full = call("get_canvas_status", dict(args, view="full"))
                full_node = full["canvas"]["nodes"][0]
                self.assertEqual(full_node["prompt"], prompt)
                self.assertIn("second", full_node["log_tail"])
                unchanged = call(
                    "get_canvas_status", dict(args, since=status["revision"])
                )
                self.assertTrue(unchanged["unchanged"])
                self.assertNotIn("canvas", unchanged)
                logs = call("get_node_runs", dict(
                    args, node_id=node["node_id"], run_id=node["run_id"], tail=1
                ))
                self.assertEqual(logs["lines"], ["second"])
                self.assertNotIn("log", logs)


if __name__ == "__main__":
    unittest.main()

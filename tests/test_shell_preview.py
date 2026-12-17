"""Shell read-only preview acceptance checks through the MCP dispatcher."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import mcp_server, store


class ShellPreviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name)
        env = patch.dict(os.environ, CLI_MESH_HOME=str(self.cwd / "data"),
                         CLI_MESH_MAX_CONCURRENT="2")
        env.start()
        self.addCleanup(env.stop)
        store.create_or_get_session("s", "Demo", "shell")
        store.create_canvas("s", "DAG", canvas_id="c")
        lines = [f"hit-{i:02d} " + ("x" * (200 if i == 7 else 4)) for i in range(8)]
        (self.cwd / "sample.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (self.cwd / "private.txt").write_text(
            "hit normal\ntoken=SECRET_LEAK_123 hit\n", encoding="utf-8")

    def dispatch(self, node_id, prompt):
        return mcp_server._handle_tool_call("dispatch_cli", {
            "session_id": "s", "canvas_id": "c", "cwd": str(self.cwd),
            "cli": "shell", "node_id": node_id, "label": node_id, "prompt": prompt,
        })["node"]

    def assertBoundedPreview(self, preview):
        self.assertTrue(preview)
        self.assertLessEqual(len(preview["lines"]), 6)
        self.assertTrue(all(len(line) <= 160 for line in preview["lines"]))
        self.assertEqual(preview["line_count"], 8)
        self.assertTrue(preview["truncated"])

    def test_dispatch_cli_sync_grep_preview_is_bounded(self):
        node = self.dispatch("search", "grep -n hit sample.txt")
        self.assertEqual(node["status"], "done", node.get("reason"))
        self.assertBoundedPreview(node["shell_preview"])

    def test_sensitive_line_not_leaked_into_preview(self):
        node = self.dispatch("secret", "grep -n hit private.txt")
        self.assertEqual(node["status"], "done", node.get("reason"))
        preview = node["shell_preview"]
        rendered = json.dumps(preview, ensure_ascii=False)
        self.assertIn("hit normal", rendered)
        self.assertNotIn("SECRET_LEAK_123", json.dumps(node, ensure_ascii=False))

    def test_plain_and_multi_command_do_not_return_preview(self):
        echo = self.dispatch("plain", "echo preview-me")
        self.assertEqual(echo["status"], "done", echo.get("reason"))
        self.assertFalse(echo.get("shell_preview"))
        self.assertNotIn("preview-me", json.dumps(echo, ensure_ascii=False))
        multi = self.dispatch("multi", "grep -n hit sample.txt && echo done")
        self.assertEqual(multi["status"], "done", multi.get("reason"))
        self.assertFalse(multi.get("shell_preview"))

    def test_grep_no_match_keeps_failed_with_no_match_preview(self):
        node = self.dispatch("missing", "grep -n zzz-not-found sample.txt")
        self.assertEqual(node["status"], "failed")
        self.assertEqual(node.get("exit_code"), 1)
        self.assertTrue(node.get("shell_preview", {}).get("no_match"))

    def test_batch_wait_default_receipt_previews_each_node(self):
        result = mcp_server._handle_tool_call("dispatch_batch", {
            "session_id": "s", "canvas_id": "c", "cwd": str(self.cwd), "cli": "shell",
            "tasks": [
                {"node_id": "searched", "label": "searched",
                 "prompt": "grep -n hit sample.txt"},
                {"node_id": "absent", "label": "absent",
                 "prompt": "grep -n zzz-not-found sample.txt"},
                {"node_id": "plain", "label": "plain", "prompt": "echo plain"},
            ],
        })
        self.assertTrue(result["ok"], result)
        wait = mcp_server._handle_tool_call("wait_for_tasks", {
            "session_id": "s", "canvas_id": "c", "node_ids": result["node_ids"],
            "timeout_seconds": 20,
        })
        self.assertEqual(wait["event"], "attention")
        nodes = {item["node_id"]: item for item in wait["nodes"]}
        self.assertBoundedPreview(nodes["searched"]["shell_preview"])
        self.assertEqual(nodes["absent"]["status"], "failed")
        self.assertTrue(nodes["absent"]["shell_preview"].get("no_match"))
        self.assertFalse(nodes["plain"].get("shell_preview"))


class PreviewFilterTests(unittest.TestCase):
    def test_sanitization_and_untrusted_output(self):
        from core.shell_preview import Preview
        preview = Preview("rg -n 'alpha|beta' docs")
        for line in ("\x1b[32malpha\x1b[0m", "-----BEGIN PRIVATE KEY-----", "hidden",
                     "-----END PRIVATE KEY-----", "x" * 220, "end"):
            preview.feed(line)
        data = preview.finish(0)
        self.assertEqual(data["lines"][0], "alpha")
        self.assertNotIn("hidden", str(data))
        self.assertTrue(data["truncated"])
        self.assertEqual(len(data["lines"][4]), 160)

    def test_simple_search_only(self):
        from core.shell_preview import Preview
        for cmd in ("git grep pattern", "rg -n x", "/usr/bin/grep x a", "ls -1"):
            self.assertIsNotNone(Preview(cmd).finish(0))
        for cmd in ("echo test", "ls | cat", "grep x a && ls", "rg x > out",
                    "ls $(pwd)", "ls\necho a", "ls `pwd`", "git diff"):
            self.assertIsNone(Preview(cmd).finish(0))
        self.assertIsNone(Preview("grep nope x").finish(2))


if __name__ == "__main__":
    unittest.main()

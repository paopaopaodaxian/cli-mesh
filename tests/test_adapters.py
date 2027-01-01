import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import mcp_server, store
from core.runner import DEFAULT_ADAPTERS, PROJECT_ROOT, build_command, load_adapters


ADAPTERS_PATH = Path(__file__).resolve().parents[1] / "config" / "adapters.json"
EXPECTED_ADAPTERS = {"deepseek", "kimi", "agy", "codex", "claude", "qwen", "gemini", "shell"}
REQUIRED_FIELDS = {"name", "color", "cmd", "default_timeout"}


class AdapterConfigTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads(ADAPTERS_PATH.read_text(encoding="utf-8"))

    def test_config_is_valid_and_contains_all_adapters(self):
        self.assertIsInstance(self.config, dict)
        self.assertIn("adapters", self.config)
        self.assertIsInstance(self.config["adapters"], dict)
        self.assertEqual(set(self.config["adapters"]), EXPECTED_ADAPTERS)

    def test_each_adapter_has_required_fields_with_valid_values(self):
        for adapter_id, spec in self.config["adapters"].items():
            with self.subTest(adapter=adapter_id):
                self.assertIsInstance(spec, dict)
                self.assertTrue(REQUIRED_FIELDS.issubset(spec))
                self.assertIsInstance(spec["name"], str)
                self.assertTrue(spec["name"].strip())
                self.assertRegex(spec["color"], r"^#[0-9a-fA-F]{6}$")
                self.assertIsInstance(spec["cmd"], list)
                self.assertTrue(spec["cmd"])
                self.assertTrue(
                    all(isinstance(part, str) and part for part in spec["cmd"])
                )
                self.assertIsInstance(spec["default_timeout"], int)
                self.assertNotIsInstance(spec["default_timeout"], bool)
                self.assertGreater(spec["default_timeout"], 0)

    def test_each_command_contains_prompt_placeholder(self):
        for adapter_id, spec in self.config["adapters"].items():
            with self.subTest(adapter=adapter_id):
                self.assertIn("{prompt}", spec["cmd"])

    def test_load_adapters_loads_all_configured_adapters(self):
        with patch.dict(os.environ, {"CLI_MESH_ADAPTERS": str(ADAPTERS_PATH)}):
            loaded = load_adapters()

        self.assertEqual(set(loaded), EXPECTED_ADAPTERS)
        for adapter_id, spec in self.config["adapters"].items():
            with self.subTest(adapter=adapter_id):
                self.assertEqual(loaded[adapter_id], spec)

    def test_agy_fallback_and_command_arguments(self):
        self.assertEqual(DEFAULT_ADAPTERS["agy"], self.config["adapters"]["agy"])
        with tempfile.TemporaryDirectory() as temp:
            local = Path(temp, ".local/bin/agy")
            local.parent.mkdir(parents=True)
            local.touch(mode=0o700)
            prompt = "/review 'x' $(echo ignored)\nline 2"
            with patch.dict(os.environ, HOME=temp, PATH=temp):
                args, shell, _, _ = build_command("agy", prompt, temp, DEFAULT_ADAPTERS)
            self.assertFalse(shell)
            self.assertEqual(args, [str(local), "--disable-slash-commands",
                                    "--output-format", "text", "-p", prompt])

    def test_agy_discussion_via_cli_and_mcp(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(
            os.environ, CLI_MESH_HOME=str(Path(temp, "data")), HOME=temp,
            CLI_MESH_ADAPTERS=str(ADAPTERS_PATH), PATH=temp,
        ):
            fake = Path(temp, "agy")
            fake.write_text(
                "#!/bin/sh\n"
                'case "$5" in *CLI_MESH_ANSWER_BEGIN*) ;; *) exit 2 ;; esac\n'
                'echo CLI_MESH_ANSWER_BEGIN\necho AGY_OK\necho CLI_MESH_ANSWER_END\n'
            )
            fake.chmod(0o700)
            store.create_or_get_session("s", "Demo", "codex")
            store.create_canvas("s", "HUD", canvas_id="main")
            spec = dict(session_id="s", canvas_id="main", cli="agy", task_type="discussion",
                        cwd=temp, label="AGY", prompt="review")
            via_mcp = mcp_server._handle_tool_call("dispatch_cli", dict(spec, node_id="mcp"))
            args = [sys.executable, "-B", str(PROJECT_ROOT / "cli_mesh.py"), "run", "--node-id", "cli"]
            for key, value in spec.items():
                args.extend(["--" + key.replace("_", "-"), value])
            via_cli = json.loads(subprocess.check_output(args, text=True))
            for node in (via_mcp["node"], via_cli):
                self.assertEqual(node["cli"], "agy")
                self.assertEqual(node["status"], "done", node)
                self.assertEqual(node["delivery"]["answer"], "AGY_OK")


if __name__ == "__main__":
    unittest.main()

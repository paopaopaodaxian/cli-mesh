import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from core.runner import load_adapters


ADAPTERS_PATH = Path(__file__).resolve().parents[1] / "config" / "adapters.json"
EXPECTED_ADAPTERS = {"deepseek", "kimi", "codex", "claude", "qwen", "gemini", "shell"}
REQUIRED_FIELDS = {"name", "color", "cmd", "default_timeout"}


class AdapterConfigTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads(ADAPTERS_PATH.read_text(encoding="utf-8"))

    def test_config_is_valid_and_contains_all_seven_adapters(self):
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

    def test_load_adapters_loads_all_seven_configured_adapters(self):
        with patch.dict(os.environ, {"CLI_MESH_ADAPTERS": str(ADAPTERS_PATH)}):
            loaded = load_adapters()

        self.assertEqual(set(loaded), EXPECTED_ADAPTERS)
        for adapter_id, spec in self.config["adapters"].items():
            with self.subTest(adapter=adapter_id):
                self.assertEqual(loaded[adapter_id], spec)


if __name__ == "__main__":
    unittest.main()

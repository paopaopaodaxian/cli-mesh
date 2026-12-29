import json
import tempfile
import unittest
from pathlib import Path

from core.native_usage import read


def codex_record(input_tokens, cached_tokens, output_tokens, total_tokens):
    usage = {
        "input_tokens": input_tokens,
        "cached_input_tokens": cached_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
    }
    return {
        "type": "event_msg",
        "payload": {"type": "token_count", "info": {"total_token_usage": usage}},
    }


class NativeUsageTests(unittest.TestCase):
    def test_codex_uses_last_valid_cumulative_usage(self):
        records = [
            codex_record(100, 60, 10, 110),
            codex_record(220, 120, 30, 250),
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "codex.jsonl"
            contents = "\n".join(json.dumps(record) for record in records)
            path.write_text(contents + "\n{broken\n", encoding="utf-8")
            self.assertEqual(
                read("Codex", path),
                {"total_tokens": 250, "cached_tokens": 120, "input_tokens": 220,
                 "output_tokens": 30, "source": "actual", "model": "Codex"},
            )

    def test_antigravity_sums_responses_and_ignores_user_input(self):
        response = {
            "type": "PLANNER_RESPONSE",
            "input_tokens": 100,
            "output_tokens": 10,
            "cache_read_tokens": 400,
            "model": "test",
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "antigravity.jsonl"
            lines = [response, response, {"type": "USER_INPUT", "input_tokens": 999}]
            path.write_text(
                "\n".join(json.dumps(line) for line in lines) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(
                read("Antigravity", path),
                {"total_tokens": 1020, "cached_tokens": 800, "input_tokens": 1000,
                 "output_tokens": 20, "source": "actual", "model": "test",
                 "cache_stats": {"requests": 2, "cold_requests": 0,
                                 "cold_input_tokens": 0, "max_context": 500}},
            )

import json
import tempfile
import unittest
from pathlib import Path

from core.native_usage import read


def codex_snapshot(input_tokens, cached_tokens, output_tokens, total_tokens):
    return {
        "type": "event_msg",
        "payload": {
            "type": "token_count",
            "info": {"total_token_usage": {
                "input_tokens": input_tokens,
                "cached_input_tokens": cached_tokens,
                "output_tokens": output_tokens,
                "total_tokens": total_tokens,
            }},
        },
    }


def codex_delta(input_tokens, cached_tokens, output_tokens, total_tokens, model="gpt-codex"):
    return {
        "type": "token_usage_record",
        "payload": {
            "model": model,
            "usage": {
                "input_tokens": input_tokens,
                "cached_input_tokens": cached_tokens,
                "output_tokens": output_tokens,
                "total_tokens": total_tokens,
            },
        },
    }


def read_records(controller, records, *, broken_json=False):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "native.jsonl"
        contents = "\n".join(json.dumps(record) for record in records) + "\n"
        if broken_json:
            contents += "{broken\n"
        path.write_text(contents, encoding="utf-8")
        return read(controller, path)


class Native013Tests(unittest.TestCase):
    def test_codex_sums_deltas_and_ignores_cumulative_snapshots(self):
        records = [
            codex_snapshot(1000, 400, 100, 1100),
            codex_delta(100, 40, 10, 110, "gpt-a"),
            codex_snapshot(2000, 800, 200, 2200),
            codex_delta(50, 20, 5, 55, "gpt-b"),
        ]
        self.assertEqual(read_records("Codex", records), {
            "source": "actual",
            "model": "gpt-a, gpt-b",
            "input_tokens": 150,
            "output_tokens": 15,
            "total_tokens": 165,
            "cached_tokens": 60,
        })

    def test_codex_falls_back_to_last_valid_snapshot_for_invalid_deltas(self):
        records = [
            {"type": "turn_context", "payload": {"model": "gpt-legacy"}},
            {"type": "token_usage_record", "payload": []},
            {"type": "token_usage_record", "payload": {"usage": []}},
            codex_delta(900, 0, 90, True),
            codex_delta(900, 0, 90, -1),
            codex_delta(900, 0, 90, "990"),
            codex_snapshot(200, 80, 20, 220),
            codex_snapshot(999, 0, 99, 0),
            codex_snapshot(300, 100, 30, 330),
        ]
        self.assertEqual(read_records("Codex", records, broken_json=True), {
            "source": "actual",
            "model": "gpt-codex, gpt-legacy",
            "input_tokens": 300,
            "output_tokens": 30,
            "total_tokens": 330,
            "cached_tokens": 100,
        })

    def test_codex_sanitizes_delta_fields_without_double_counting(self):
        records = [
            codex_snapshot(1000, 400, 100, 1100),
            codex_delta(True, -5, "8", 10),
            codex_delta(12, 5, 8, 20),
        ]
        self.assertEqual(read_records("Codex", records), {
            "source": "actual",
            "model": "gpt-codex",
            "input_tokens": 12,
            "output_tokens": 8,
            "total_tokens": 30,
            "cached_tokens": 5,
        })

    def test_antigravity_cache_stats_and_invalid_inputs(self):
        records = [
            {"type": "PLANNER_RESPONSE", "model": "agy-b", "input_tokens": 100,
             "output_tokens": 10, "cache_read_tokens": 400},
            {"type": "PLANNER_RESPONSE", "model": "agy-a", "input_tokens": 50,
             "output_tokens": 5, "cache_read_tokens": 0},
            {"type": "PLANNER_RESPONSE", "input_tokens": 0,
             "output_tokens": 2, "cache_read_tokens": 0},
            {"type": "PLANNER_RESPONSE", "model": 7, "input_tokens": True,
             "output_tokens": -8, "cache_read_tokens": False},
            {"type": "PLANNER_RESPONSE", "input_tokens": -10,
             "output_tokens": "6", "cache_read_tokens": "30"},
            {"type": "PLANNER_RESPONSE", "input_tokens": "90",
             "output_tokens": None, "cache_read_tokens": None},
            {"type": "PLANNER_RESPONSE", "input_tokens": 20,
             "output_tokens": 1, "cache_read_tokens": 30},
            {"type": "USER_INPUT", "input_tokens": 999, "output_tokens": 999},
        ]
        result = read_records("Antigravity", records, broken_json=True)
        self.assertEqual(result, {
            "source": "actual",
            "model": "agy-a, agy-b",
            "input_tokens": 600,
            "output_tokens": 18,
            "total_tokens": 618,
            "cached_tokens": 430,
            "cache_stats": {
                "requests": 7,
                "cold_requests": 1,
                "cold_input_tokens": 50,
                "max_context": 500,
            },
        })
        self.assertTrue(all(type(value) is int for value in result["cache_stats"].values()))


if __name__ == "__main__":
    unittest.main()

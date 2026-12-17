import unittest

from core.context_samples import collect


def context(model):
    return {"type": "turn_context", "payload": {"model": model}}


def token_count(input_tokens=2, output_tokens=3, *, total=10, at="t1", limit=100):
    info = {
        "last_token_usage": {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
        },
        "model_context_window": limit,
    }
    if total is not None:
        info["total_token_usage"] = {"total_tokens": total}
    return {
        "timestamp": at,
        "type": "event_msg",
        "payload": {"type": "token_count", "info": info},
    }


class ContextSamplesTests(unittest.TestCase):
    def test_antigravity_keeps_recent_five_for_latest_model(self):
        records = [{
            "type": "PLANNER_RESPONSE", "model": "old", "input_tokens": 1,
            "output_tokens": 1, "created_at": "old",
        }]
        for index in range(6):
            records.append({
                "type": "PLANNER_RESPONSE",
                "model": "new",
                "input_tokens": index + 1,
                "cache_read_tokens": 1 if index == 0 else 0,
                "output_tokens": 2,
                "created_at": str(index + 1),
            })
        result = collect("Antigravity", iter(records))
        self.assertEqual([sample["at"] for sample in result], ["2", "3", "4", "5", "6"])
        self.assertEqual(result[0], {
            "model": "new", "used": 4, "input": 2, "output": 2,
            "limit": None, "at": "2",
        })

    def test_antigravity_defaults_and_rejects_invalid_usage(self):
        valid = {"type": "PLANNER_RESPONSE", "input_tokens": 2, "output_tokens": 3}
        records = [
            {},
            {"type": "PLANNER_RESPONSE", "input_tokens": True, "output_tokens": 1},
            {"type": "PLANNER_RESPONSE", "input_tokens": 1, "output_tokens": -1},
            {"type": "PLANNER_RESPONSE", "input_tokens": 0, "output_tokens": 1},
            {"type": "PLANNER_RESPONSE", "input_tokens": 1, "output_tokens": 1,
             "cache_read_tokens": False},
            valid,
        ]
        self.assertEqual(collect("Antigravity", iter(records)), [{
            "model": "", "used": 5, "input": 2, "output": 3,
            "limit": None, "at": "",
        }])

    def test_codex_deduplicates_snapshots_within_each_turn(self):
        records = iter([
            context("codex"),
            token_count(),
            token_count(at="duplicate"),
            token_count(total=20, at="t2"),
            context("codex"),
            token_count(at="next-turn"),
        ])
        result = collect("Codex", records)
        self.assertEqual([sample["at"] for sample in result], ["t1", "t2", "next-turn"])
        self.assertTrue(all(sample["used"] == 5 for sample in result))

    def test_codex_model_switch_and_invalid_records(self):
        cumulative_only = token_count(at="cumulative")
        del cumulative_only["payload"]["info"]["last_token_usage"]
        records = iter([
            context("old"),
            token_count(at="old"),
            context("new"),
            cumulative_only,
            token_count(input_tokens=True, at="boolean"),
            token_count(output_tokens=-1, at="negative"),
            token_count(at="new", limit=False),
        ])
        self.assertEqual(collect("Codex", records), [{
            "model": "new", "used": 5, "input": 2, "output": 3,
            "limit": None, "at": "new",
        }])


if __name__ == "__main__":
    unittest.main()

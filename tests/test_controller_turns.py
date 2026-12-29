import json
import unittest

from core.controller_turns import project


def record(kind, **payload):
    return dict(type=kind, payload=payload)


def event(name, **kwargs):
    return record("event_msg", type=name, **kwargs)


def question(text):
    return record("response_item", type="message", role="user", content=[dict(text=text)])


def delta(tid, n, model="model-A"):
    return record("token_usage_record", turn_id=tid, model=model,
                  usage=dict(total_tokens=n+1, input_tokens=n, output_tokens=1, cached_input_tokens=n//2))


def snapshot(n):
    return event("token_count", info=dict(total_token_usage=dict(
        total_tokens=n+2, input_tokens=n, output_tokens=2, cached_input_tokens=n//2)))


class ControllerTurnsTest(unittest.TestCase):
    def test_compaction_paired_messages_and_late_usage(self):
        data = project("Codex", [
            event("task_started", turn_id="a"), delta("a", 40), record("compacted"),
            record("turn_context", turn_id="a"), question("# AGENTS.md instructions\nprivate"),
            question("继续"), event("user_message", message="继续"), delta("a", 10), snapshot(999),
            event("task_complete", turn_id="a"),
            event("task_started", turn_id="b"), question("继续"),
            delta("a", 6), delta("b", 30, "model-B"), snapshot(2048)])
        a, b = data["turns"]
        self.assertEqual([r["total_tokens"] for r in a["requests"]], [41, 11, 7])
        self.assertEqual(b["total_tokens"], 31)
        self.assertEqual(b["model"], "model-B")
        self.assertEqual(a["cached_tokens"], 28)
        self.assertEqual(data["usage"]["total_tokens"], 90)
        self.assertEqual(data["unassigned_tokens"], 0)
        self.assertNotIn("private", json.dumps(data))

    def test_cumulative_snapshots_and_repeats(self):
        data = project("Codex", [question("a"), snapshot(30), snapshot(30),
                                 question("a"), snapshot(50)])
        a, b = data["turns"]
        self.assertEqual(len(a["requests"]), 1)
        self.assertEqual(a["total_tokens"], 32)
        self.assertEqual(b["total_tokens"], 20)
        self.assertEqual(b["cached_tokens"], 10)
        self.assertTrue(b["requests"][0]["snapshot"])
        self.assertEqual(data["unassigned_tokens"], 0)

    def test_reset_and_unknown_turn_not_assigned_to_latest(self):
        data = project("Codex", [question("a"), snapshot(90), question("b"), snapshot(10)])
        self.assertEqual(data["unassigned_tokens"], 12)
        self.assertIsNone(data["turns"][-1]["total_tokens"])
        data = project("Codex", [event("task_started", turn_id="a"), question("a"), delta("other", 10)])
        self.assertEqual(data["unassigned_tokens"], 11)
        self.assertEqual(data["turns"][0]["requests"], [])

    def test_agy_multiple_requests_models_and_pending(self):
        data = project("Antigravity", [
            dict(type="USER_INPUT", created_at="2026-12-21T12:00:00Z", content="<USER_REQUEST>问题</USER_REQUEST>"),
            dict(type="PLANNER_RESPONSE", model="x", input_tokens=20, cache_read_tokens=30,
                 output_tokens=3, content="secret", tool_calls=[{"name":"invoke_subagent"}]),
            dict(type="SYSTEM_MESSAGE", content="secret"),
            dict(type="PLANNER_RESPONSE", created_at="2026-12-21T12:00:10Z", model="y",
                 input_tokens=10, cache_read_tokens=9, output_tokens=5),
            dict(type="USER_INPUT", content="问题")])
        a, b = data["turns"]
        self.assertEqual((a["model"], a["duration_sec"]), ("x, y", 10))
        self.assertEqual((a["input_tokens"],a["cached_tokens"],a["output_tokens"],a["total_tokens"]), (69,39,8,77))
        self.assertEqual(len(a["requests"]), 2)
        self.assertIsNone(b["total_tokens"])
        self.assertNotIn("secret", json.dumps(data))
        self.assertEqual(data["unassigned_tokens"], 0)

    def test_no_cache_field_and_only_prompt_summary(self):
        data = project("Codex", [question("attachment metadata\n## My request:\n" + "x"*150),
                                 record("turn_context", turn_id="a"),
                                 record("token_usage_record", turn_id="a", usage={"total_tokens": 5})])
        row, = data["turns"]
        self.assertEqual(row["summary"], "x"*96)
        self.assertIsNone(row["cached_tokens"])
        self.assertEqual(row["total_tokens"], 5)

"""Unit checks for the codex exec --json stream filter."""
import json
import unittest

from core.codex_stream import Stream


def line(event):
    return json.dumps(event, ensure_ascii=False)


def item_completed(item):
    return line({"type": "item.completed", "item": item})


class CodexStreamTests(unittest.TestCase):
    def test_reconnect_is_recoverable_only_with_later_answer_and_completion(self):
        retry = line({"type": "error", "message": "Reconnecting... 2/5 (request timed out)"})
        answer = item_completed({"type": "agent_message", "phase": "final_answer", "text": "方案"})
        done = line({"type": "turn.completed"})
        for events, success in [
            ([retry, retry, answer, done], True),
            ([answer, retry, done], False),
            ([retry, answer], False),
            ([retry, done], False),
            ([retry, line({"type": "turn.failed"}), answer, done], False),
            ([retry, line({"type": "error", "message": "fatal"}), answer, done], False),
            ([answer, done, retry], False),
        ]:
            with self.subTest(events=events):
                stream = Stream()
                for event in events:
                    stream.feed(event)
                self.assertEqual(stream.finish() is None, success)
                if success:
                    self.assertEqual(stream.reconnects, 2)
                    self.assertEqual(stream.text, "方案")

    def test_final_answer_excludes_private_items_and_commentary(self):
        stream = Stream()
        events = [
            line({"type": "thread.started", "thread_id": "thread-1"}),
            line({"type": "turn.started"}),
            item_completed({"type": "reasoning", "id": "r", "text": "PRIVATE_REASONING"}),
            item_completed({
                "type": "command_execution", "id": "c", "command": "echo PRIVATE_CMD",
                "aggregated_output": "PRIVATE_OUTPUT", "exit_code": 0,
            }),
            item_completed({
                "type": "mcp_tool_call", "id": "m", "server": "srv", "tool": "PRIVATE_TOOL",
                "arguments": {"secret": "PRIVATE_ARG"},
                "result": {"content": "PRIVATE_RESULT"},
            }),
            item_completed({
                "type": "agent_message", "id": "a1", "phase": "commentary",
                "text": "PRIVATE_COMMENTARY",
            }),
            item_completed({
                "type": "agent_message", "id": "a2", "phase": "partial_answer",
                "text": "PRIVATE_PARTIAL",
            }),
            item_completed({
                "type": "agent_message", "id": "a3", "phase": "final_answer",
                "text": "最终答复",
            }),
            line({"type": "turn.completed", "usage": {
                "input_tokens": 120, "cached_input_tokens": 80, "output_tokens": 30,
                "reasoning_output_tokens": 5,
            }}),
        ]
        shown = [stream.feed(event) for event in events]
        self.assertTrue(all(value is None or isinstance(value, str) for value in shown))
        joined = "\n".join(value for value in shown if value)
        for private in ("PRIVATE_REASONING", "PRIVATE_CMD", "PRIVATE_OUTPUT",
                        "PRIVATE_TOOL", "PRIVATE_ARG", "PRIVATE_RESULT",
                        "PRIVATE_COMMENTARY", "PRIVATE_PARTIAL"):
            self.assertNotIn(private, joined)
        self.assertEqual(stream.feed(events[-2]), "最终答复")
        self.assertIsNone(stream.finish())
        self.assertEqual(stream.text, "最终答复")
        self.assertEqual(stream.error, "")
        self.assertEqual(stream.usage, {
            "model": "codex", "source": "actual",
            "input_tokens": 120, "cached_tokens": 80,
            "output_tokens": 30, "total_tokens": 150,
        })

    def test_cache_is_included_in_input_and_not_double_counted(self):
        stream = Stream()
        stream.feed(item_completed({
            "type": "agent_message", "phase": "final_answer", "text": "ok",
        }))
        stream.feed(line({"type": "turn.completed", "usage": {
            "input_tokens": 100, "cached_input_tokens": 60, "output_tokens": 20,
            "total_tokens": 999,
        }}))
        self.assertIsNone(stream.finish())
        self.assertEqual(stream.usage, {
            "model": "codex", "source": "actual",
            "input_tokens": 100, "cached_tokens": 60,
            "output_tokens": 20, "total_tokens": 120,
        })

    def test_last_valid_final_message_and_last_turn_usage_win(self):
        stream = Stream()
        stream.feed(item_completed({"type": "agent_message", "text": "old"}))
        stream.feed(item_completed({
            "type": "agent_message", "phase": "final_answer", "text": "new",
        }))
        stream.feed(line({"type": "turn.completed", "usage": {
            "input_tokens": 10, "cached_input_tokens": 4, "output_tokens": 2,
        }}))
        stream.feed(line({"type": "turn.completed", "usage": {
            "input_tokens": 20, "cached_input_tokens": 12, "output_tokens": 5,
        }}))
        self.assertIsNone(stream.finish())
        self.assertEqual(stream.text, "new")
        self.assertEqual(stream.usage["input_tokens"], 20)
        self.assertEqual(stream.usage["cached_tokens"], 12)
        self.assertEqual(stream.usage["total_tokens"], 25)

    def test_failed_turn_reports_brief_error_and_no_usage(self):
        stream = Stream()
        stream.feed(line({"type": "turn.started"}))
        shown = stream.feed(line({
            "type": "turn.failed",
            "error": {"message": "boom\nDETAIL " + "x" * 500},
        }))
        self.assertIsNone(shown)
        error = stream.finish()
        self.assertTrue(error)
        self.assertIn("boom", stream.error)
        self.assertNotIn("\n", stream.error)
        self.assertLess(len(stream.error), 260)
        self.assertIsNone(stream.usage)
        self.assertEqual(stream.text, "")

    def test_error_event_is_reported(self):
        stream = Stream()
        stream.feed(line({"type": "error", "message": "network failed"}))
        self.assertIn("network failed", stream.finish())
        self.assertIsNone(stream.usage)

    def test_incomplete_streams_report_errors_and_no_usage(self):
        empty = Stream()
        self.assertTrue(empty.finish())
        self.assertIsNone(empty.usage)

        truncated = Stream()
        truncated.feed(line({"type": "thread.started", "thread_id": "t"}))
        truncated.feed(item_completed({
            "type": "agent_message", "phase": "final_answer", "text": "partial",
        }))
        self.assertTrue(truncated.finish())
        self.assertEqual(truncated.text, "partial")
        self.assertIsNone(truncated.usage)

        no_answer = Stream()
        no_answer.feed(line({"type": "turn.completed", "usage": {
            "input_tokens": 10, "cached_input_tokens": 5, "output_tokens": 2,
        }}))
        self.assertTrue(no_answer.finish())
        self.assertEqual(no_answer.text, "")
        self.assertEqual(no_answer.usage["total_tokens"], 12)

    def test_invalid_usage_is_ignored(self):
        cases = [
            None,
            {},
            {"input_tokens": -1, "cached_input_tokens": 0, "output_tokens": 1},
            {"input_tokens": True, "cached_input_tokens": 0, "output_tokens": 1},
            {"input_tokens": 5, "cached_input_tokens": "2", "output_tokens": 1},
            {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0},
        ]
        for usage in cases:
            with self.subTest(usage=usage):
                stream = Stream()
                stream.feed(item_completed({
                    "type": "agent_message", "phase": "final_answer", "text": "ok",
                }))
                stream.feed(line({"type": "turn.completed", "usage": usage}))
                self.assertIsNone(stream.finish())
                self.assertIsNone(stream.usage)

    def test_malformed_and_non_json_lines_never_echo(self):
        stream = Stream()
        for value in ("PRIVATE raw line", "not json", "", "[]", "123", None, 42):
            self.assertIsNone(stream.feed(value))
        self.assertIsNone(stream.feed(b'{"type":"turn.started"}'))
        self.assertIsNone(stream.feed(line({"type": "unknown", "secret": "PRIVATE"})))
        self.assertTrue(stream.finish())
        self.assertNotIn("PRIVATE", stream.error)

    def test_safe_command_labels_contain_no_payload(self):
        stream = Stream()
        result = stream.feed(item_completed({
            "type": "command_execution", "command": "cat /secret/PRIVATE",
            "aggregated_output": "PRIVATE_OUTPUT",
        }))
        self.assertIsInstance(result, str)
        self.assertNotIn("PRIVATE", result)
        self.assertNotIn("cat", result)
        self.assertEqual(stream.text, "")


if __name__ == "__main__":
    unittest.main()

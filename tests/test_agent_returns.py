import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import codex_sync


def _write_jsonl(path: Path, records: List[Dict[str, Any]]) -> Path:
    with open(path, "w", encoding="utf-8") as fp:
        for record in records:
            fp.write(json.dumps(record, ensure_ascii=False) + "\n")
    return path


def _response_item(timestamp: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    return {"timestamp": timestamp, "type": "response_item", "payload": payload}


def _spawn_agent(timestamp: str, call_id: str, task_name: str, message: str) -> Dict[str, Any]:
    return _response_item(
        timestamp,
        {
            "type": "function_call",
            "name": "spawn_agent",
            "call_id": call_id,
            "arguments": json.dumps(
                {"task_name": task_name, "message": message}, ensure_ascii=False
            ),
        },
    )


def _function_output(timestamp: str, call_id: str, output: Any) -> Dict[str, Any]:
    return _response_item(
        timestamp,
        {
            "type": "function_call_output",
            "call_id": call_id,
            "output": json.dumps(output, ensure_ascii=False),
        },
    )


def _agent_message(
    timestamp: str,
    author: str,
    sender: str,
    message_type: str,
    payload_text: str,
) -> Dict[str, Any]:
    return _response_item(
        timestamp,
        {
            "type": "agent_message",
            "author": author,
            "recipient": "/root",
            "content": [
                {
                    "type": "input_text",
                    "text": (
                        f"Message Type: {message_type}\n"
                        "Task name: /root\n"
                        f"Sender: {sender}\n"
                        f"Payload:\n{payload_text}"
                    ),
                }
            ],
        },
    )


class AgentReturnTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.rollout_path = Path(self._tmp.name) / "rollout-fake.jsonl"

    def _parse(self, records: List[Dict[str, Any]]) -> Dict[str, Any]:
        _write_jsonl(self.rollout_path, records)
        parsed = codex_sync.parse_rollout(self.rollout_path)
        self.assertIsNotNone(parsed)
        return parsed

    def _nodes(self, parsed: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        self.assertEqual(len(parsed["turns"]), 1)
        return {node["node_id"]: node for node in parsed["turns"][0]["nodes"]}

    def _assert_dispatched(self, node: Dict[str, Any]):
        self.assertEqual(node["status"], "running")
        self.assertEqual(node["agent_phase"], "dispatched")
        self.assertIsNone(node["ended_at"])
        self.assertIsNone(node["duration_sec"])

    def test_two_agents_return_out_of_order(self):
        records = [
            _spawn_agent("2026-01-02T10:00:00.000Z", "fake_alpha", "alpha", "检查布局"),
            _function_output(
                "2026-01-02T10:00:01.000Z",
                "fake_alpha",
                {"task_name": "/root/alpha"},
            ),
            _spawn_agent("2026-01-02T10:00:05.000Z", "fake_beta", "beta", "检查样式"),
            _function_output(
                "2026-01-02T10:00:06.000Z",
                "fake_beta",
                {"task_name": "/root/beta"},
            ),
        ]

        dispatched = self._nodes(self._parse(records))
        self._assert_dispatched(dispatched["call_fake_alpha"])
        self._assert_dispatched(dispatched["call_fake_beta"])
        self.assertEqual(dispatched["call_fake_alpha"]["prompt"], "检查布局")

        records.extend(
            [
                _agent_message(
                    "2026-01-02T10:00:15.000Z",
                    "/root/beta",
                    "/root/beta",
                    "FINAL_ANSWER",
                    "样式通过",
                ),
                _agent_message(
                    "2026-01-02T10:00:30.000Z",
                    "/root/alpha",
                    "/root/alpha",
                    "FINAL_ANSWER",
                    "检查通过",
                ),
            ]
        )

        returned = self._nodes(self._parse(records))
        alpha = returned["call_fake_alpha"]
        beta = returned["call_fake_beta"]
        self.assertEqual(alpha["status"], "done")
        self.assertEqual(alpha["agent_phase"], "returned")
        self.assertEqual(alpha["ended_at"], "2026-01-02T10:00:30.000Z")
        self.assertEqual(alpha["duration_sec"], 30.0)
        self.assertEqual(alpha["log_text"], "检查通过")
        self.assertEqual(beta["status"], "done")
        self.assertEqual(beta["agent_phase"], "returned")
        self.assertEqual(beta["ended_at"], "2026-01-02T10:00:15.000Z")
        self.assertEqual(beta["duration_sec"], 10.0)
        self.assertEqual(beta["log_text"], "样式通过")

    def test_regular_message_does_not_complete_agent(self):
        records = [
            _spawn_agent("2026-01-02T11:00:00.000Z", "fake_alpha", "alpha", "检查布局"),
            _function_output(
                "2026-01-02T11:00:01.000Z",
                "fake_alpha",
                {"task_name": "/root/alpha"},
            ),
            _agent_message(
                "2026-01-02T11:00:05.000Z",
                "/root/alpha",
                "/root/alpha",
                "MESSAGE",
                "仍在检查",
            ),
        ]

        node = self._nodes(self._parse(records))["call_fake_alpha"]
        self.assertEqual(node["status"], "running")
        self.assertEqual(node["agent_phase"], "running")
        self.assertIsNone(node["ended_at"])
        self.assertIsNone(node["duration_sec"])
        self.assertEqual(node["log_text"], "仍在检查")

    def test_missing_then_late_reply(self):
        records = [
            _spawn_agent("2026-01-02T11:00:00Z", "one", "alpha", "检查"),
            _function_output("2026-01-02T11:00:01Z", "one", {"task_name": "/root/alpha"}),
            {"type":"event_msg", "payload":{"type":"task_complete"}},
        ]
        node = self._nodes(self._parse(records))["call_one"]
        self.assertEqual(node["status"], "unknown")
        self.assertIsNone(node["ended_at"])
        records.append(_agent_message("2026-01-02T11:00:24Z", "/root/alpha", "/root/alpha", "FINAL_ANSWER", "通过"))
        node = self._nodes(self._parse(records))["call_one"]
        self.assertEqual(node["duration_sec"], 24)
        self.assertEqual(node["agent_phase"], "returned")

    def test_reused_name_and_quoted_reply(self):
        records = [
            _spawn_agent("2026-01-02T11:00:00Z", "one", "alpha", "检查"),
            _spawn_agent("2026-01-02T11:00:10Z", "two", "alpha", "复查"),
            _agent_message("2026-01-02T11:00:20Z", "/root/alpha", "/root/alpha", "FINAL_ANSWER", "完成"),
        ]
        nodes = self._nodes(self._parse(records))
        self.assertEqual(nodes["call_one"]["status"], "unknown")
        self.assertEqual(nodes["call_two"]["duration_sec"], 10)
        records[-1]["payload"].update(type="message", role="assistant")
        self.assertEqual(self._nodes(self._parse(records))["call_two"]["status"], "running")

    def test_dispatch_error_is_failed(self):
        records = [
            _spawn_agent("2026-01-02T12:00:00.000Z", "fake_alpha", "alpha", "检查布局"),
            _function_output(
                "2026-01-02T12:00:02.000Z",
                "fake_alpha",
                {"error": "dispatch failed"},
            ),
        ]

        node = self._nodes(self._parse(records))["call_fake_alpha"]
        self.assertEqual(node["status"], "failed")

    def test_wrong_sender_does_not_match_agent(self):
        records = [
            _spawn_agent("2026-01-02T13:00:00.000Z", "fake_alpha", "alpha", "检查布局"),
            _function_output(
                "2026-01-02T13:00:01.000Z",
                "fake_alpha",
                {"task_name": "/root/alpha"},
            ),
            _agent_message(
                "2026-01-02T13:00:10.000Z",
                "/root/alpha",
                "/root/beta",
                "FINAL_ANSWER",
                "不应匹配",
            ),
        ]

        node = self._nodes(self._parse(records))["call_fake_alpha"]
        self._assert_dispatched(node)
        self.assertNotEqual(node["log_text"], "不应匹配")


if __name__ == "__main__":
    unittest.main()

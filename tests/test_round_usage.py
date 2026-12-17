import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core import usage


def usage_record(model, input_other, cache_read, cache_creation, output):
    return {
        "type": "usage.record",
        "model": model,
        "usage": {
            "inputOther": input_other,
            "inputCacheRead": cache_read,
            "inputCacheCreation": cache_creation,
            "output": output,
        },
    }


class RoundUsageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cwd = self.root / "workspace"
        self.cwd.mkdir()
        self.sid = "session_12345678-1234-1234-1234-123456789abc"
        session_dir = self.root / "sessions" / "project" / self.sid
        (session_dir / "agents/main").mkdir(parents=True)
        self.state = session_dir / "state.json"
        self.state.write_text(
            json.dumps({"id": self.sid, "cwd": str(self.cwd)}), encoding="utf-8"
        )
        self.wire = session_dir / "agents/main/wire.jsonl"
        baseline = usage_record("baseline", 100, 200, 300, 400)
        baseline["padding"] = "x" * 1024
        self.wire.write_text(json.dumps(baseline) + "\n", encoding="utf-8")
        environment = mock.patch.dict(
            os.environ, CLI_MESH_KIMI_SESSIONS=str(self.root / "sessions")
        )
        environment.start()
        self.addCleanup(environment.stop)

    def resumed_meter(self):
        meter = usage.Meter("kimi", "x")
        self.assertIs(meter.resume(self.sid, str(self.cwd)), True)
        return meter

    def append_records(self, *records):
        with self.wire.open("a", encoding="utf-8") as stream:
            for record in records:
                stream.write(json.dumps(record) + "\n")

    def test_finish_counts_only_new_records_and_separates_cached_input(self):
        meter = self.resumed_meter()
        self.append_records(
            usage_record("kimi-b", 1, 2, 3, 4),
            usage_record("kimi-a", 10, 20, 30, 40),
        )

        self.assertEqual(
            meter.finish(str(self.cwd)),
            {
                "model": "kimi-a, kimi-b",
                "source": "actual",
                "input_tokens": 66,
                "output_tokens": 44,
                "cached_tokens": 22,
                "total_tokens": 110,
            },
        )

    def test_finish_without_new_records_is_estimated(self):
        meter = self.resumed_meter()

        self.assertEqual(
            meter.finish(str(self.cwd)),
            {
                "model": "kimi",
                "source": "estimated",
                "input_tokens": 1,
                "output_tokens": 0,
                "cached_tokens": 0,
                "total_tokens": 1,
            },
        )

    def test_replaced_wire_file_is_estimated(self):
        meter = self.resumed_meter()
        replacement = self.wire.with_name("replacement.jsonl")
        replacement.write_text(
            json.dumps(usage_record("new-model", 1, 2, 3, 4)) + "\n",
            encoding="utf-8",
        )
        replacement.replace(self.wire)

        self.assertEqual(meter.finish(str(self.cwd))["source"], "estimated")

    def test_truncated_wire_file_is_estimated(self):
        meter = self.resumed_meter()
        self.wire.write_text("", encoding="utf-8")
        self.append_records(usage_record("new-model", 1, 2, 3, 4))

        self.assertEqual(meter.finish(str(self.cwd))["source"], "estimated")

    def test_resume_rejects_mismatched_cwd(self):
        self.state.write_text(
            json.dumps({"id": self.sid, "cwd": str(self.root / "elsewhere")}),
            encoding="utf-8",
        )
        meter = usage.Meter("kimi", "x")

        self.assertIs(meter.resume(self.sid, str(self.cwd)), False)


if __name__ == "__main__":
    unittest.main()

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import review, runner, store


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name) / "work"
        self.cwd.mkdir()
        env = mock.patch.dict(os.environ, CLI_MESH_HOME=str(Path(tmp.name) / "home"))
        env.start()
        self.addCleanup(env.stop)
        store.create_or_get_session("s", "Delivery", "shell")
        store.create_canvas("s", "DAG", canvas_id="c")
        self.options = dict(session_id="s", canvas_id="c", cwd=str(self.cwd),
                            cli="shell", label="Delivery")

    def dispatch(self, nid, prompt, **kwargs):
        return runner.run_node(**self.options, node_id=nid, prompt=prompt, **kwargs)

    def test_handoff_approval_repeat_and_stale_run(self):
        prompt = ("printf '%s\\n' '{\"summary\":\"ready\","
                  "\"open_risks\":[\"docs\"],\"exit_code\":5}' > \"$CLI_MESH_RESULT\"")
        node = self.dispatch("deliver", prompt, require_review=True)
        self.assertEqual(node["status"], "review")
        self.assertEqual(node["exit_code"], 0)
        self.assertIsInstance(node["handoff"], dict)
        self.assertEqual(node["handoff"]["summary"], "ready")
        self.assertEqual(node["handoff"]["exit_code"], 0)
        self.assertEqual(node["handoff"]["open_risks"], ["docs"])

        old_run_id = node["run_id"]
        approved = review.decide("s", "c", "deliver", old_run_id, "approve", "ok")
        self.assertEqual(approved["status"], "done")
        self.assertEqual(approved["exit_code"], 0)
        with self.assertRaises(ValueError):
            review.decide("s", "c", "deliver", old_run_id, "approve", "again")

        rerun = runner.rerun_node("s", "c", "deliver", blocking=True)
        self.assertEqual(rerun["status"], "review")
        self.assertNotEqual(rerun["run_id"], old_run_id)
        with self.assertRaises(ValueError):
            review.decide("s", "c", "deliver", old_run_id, "approve", "stale")
        self.assertEqual(review.decide("s", "c", "deliver", rerun["run_id"],
                                      "approve", "ok")["status"], "done")

    def test_reject_requires_reason(self):
        node = self.dispatch("reject", ":", require_review=True)
        with self.assertRaises(ValueError):
            review.decide("s", "c", "reject", node["run_id"], "reject", "  ")
        rejected = review.decide("s", "c", "reject", node["run_id"], "reject", "not ready")
        self.assertEqual(rejected["status"], "failed")
        self.assertIn("not ready", rejected["reason"])
        with self.assertRaises(ValueError):
            review.decide("s", "c", "reject", node["run_id"], "reject", "again")

    def test_direct_parent_inputs_are_sanitized(self):
        self.dispatch("root", ":")
        parent = self.dispatch(
            "parent",
            "printf '%s\\n' '{\"summary\":\"parent summary\",\"open_risks\":[]}' "
            "> \"$CLI_MESH_RESULT\"",
            parent_ids=["root"],
        )
        child = self.dispatch("child", "cp \"$CLI_MESH_INPUTS\" inputs.json",
                         parent_ids=["parent"])
        self.assertEqual(child["status"], "done")
        inputs = json.loads((self.cwd / "inputs.json").read_text(encoding="utf-8"))
        self.assertEqual(len(inputs), 1)
        self.assertEqual(inputs[0]["node_id"], "parent")
        self.assertEqual(inputs[0]["run_id"], parent["run_id"])
        self.assertEqual(inputs[0]["summary"], "parent summary")
        self.assertEqual(inputs[0]["open_risks"], [])
        for item in inputs:
            for key in ("prompt", "log_tail", "command"):
                self.assertNotIn(key, item)

    def test_review_releases_or_blocks_queued_child(self):
        for action, expected in (("approve", "done"), ("reject", "blocked")):
            node = self.dispatch(action, ":", require_review=True)
            child = "child_" + action
            waiting = self.dispatch(child, "touch " + child, parent_ids=[action])
            self.assertEqual(waiting["status"], "queued")
            self.assertFalse((self.cwd / child).exists())
            review.decide("s", "c", action, node["run_id"], action, "checked")
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                actual = store.get_node("s", "c", child)["status"]
                if actual == expected:
                    break
                time.sleep(0.05)
            self.assertEqual(actual, expected)
            self.assertEqual((self.cwd / child).exists(), action == "approve")

    def test_shared_output_must_match_review(self):
        node = self.dispatch("a", "echo ok > a", artifacts=["a"], require_review=True)
        (self.cwd / "a").write_text("new")
        with self.assertRaisesRegex(ValueError, "变化"):
            review.decide("s", "c", "a", node["run_id"], "approve")
        self.assertEqual((self.cwd / "a").read_text(), "new")

    def test_pending_review_survives_collection(self):
        node = self.dispatch("a", ":", require_review=True)
        store.gc(days=0, max_canvases=0, mode="delete_all")
        self.assertEqual(review.pending()[0]["run_id"], node["run_id"])
        self.assertEqual(store.get_node("s", "c", "a")["status"], "review")

    def test_malformed_report_cannot_replace_execution_result(self):
        node = self.dispatch("a", 'echo bad > "$CLI_MESH_RESULT"')
        self.assertEqual(node["handoff"]["status"], "done")
        self.assertIn("已忽略", node["handoff"]["open_risks"][0])

    def test_raw_uuid_resolves_only_unambiguous_canvas(self):
        raw = "00000000-1234-4567-8901-000000000000"
        for initiator in ("codex", "agy"):
            sid = store.normalize_session_id(raw, initiator)
            store.create_or_get_session(sid, "test", initiator)
            store.create_canvas(sid, "demo", canvas_id="c")
            if initiator == "codex":
                self.assertEqual(store.resolve_effective_session_id(raw, "c"), sid)
        with self.assertRaises(ValueError):
            store.resolve_effective_session_id(raw, "c")


if __name__ == "__main__":
    unittest.main()

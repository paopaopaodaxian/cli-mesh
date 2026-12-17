import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core import control, mcp_server, review, rollup, runner, store, usage


class EfficiencyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "mesh"
        env = mock.patch.dict(os.environ, CLI_MESH_HOME=str(self.home),
                              CLI_MESH_KIMI_SESSIONS=str(self.root / "kimi"),
                              CLI_MESH_CODEX_DB=str(self.root / "empty.db"),
                              CLI_MESH_AGY_DB=str(self.root / "empty-agy.db"))
        env.start()
        self.addCleanup(env.stop)
        self.key = dict(session_id="s", canvas_id="c")
        store.create_or_get_session("s", "test", "codex")
        store.create_canvas("s", "demo", canvas_id="c")

    def run_job(self, nid, prompt, **kw):
        return runner.run_node(**self.key, node_id=nid, label=nid, cli="shell",
                               prompt=prompt, cwd=str(self.root), **kw)

    def test_explicit_controller_wins_even_with_both_environments(self):
        with mock.patch.dict(os.environ, ANTIGRAVITY_CONVERSATION_ID="a"*20, CODEX_THREAD_ID="c"*20):
            for who, char in (("agy","a"), ("codex","c")):
                a = mcp_server._handle_tool_call("create_canvas", dict(initiator=who, canvas_name="shared"))
                self.assertEqual(a["session"]["session_id"], who+"_"+char*12)

    def test_wait_for_completion_no_log_reads(self):
        self.run_job("short", "sleep .2; echo OK", background=True)
        with mock.patch.object(store, "_read_tail_lines", side_effect=AssertionError("read logs")):
            data = control.status(dict(self.key, wait_seconds=5))
            self.assertEqual(data["canvas"]["nodes"][0]["status"], "done")
            same = control.status(dict(self.key, since=data["revision"]))
            self.assertTrue(same["unchanged"])
        with self.assertRaises(ValueError):
            control.status(dict(self.key, wait_seconds=61))

    def test_review_interrupts_dependent_wait_only(self):
        a = self.run_job("approve", ":", require_review=True)
        self.run_job("child", ":", parent_ids=["approve"])
        args = dict(self.key, wait_seconds=5, node_ids=["child"])
        waiting = control.status(args)
        self.assertEqual(waiting["review_node_id"], "approve")
        review.decide("s", "c", "approve", a["run_id"], "approve")
        self.assertEqual(control.status(args)["canvas"]["nodes"][0]["status"], "done")
        self.assertNotEqual(control.status(args)["revision"], waiting["revision"])

    def test_oversized_log_and_full_history_opt_in(self):
        n = self.run_job("large", "printf '%08000d' 1")
        a = dict(self.key, node_id="large", run_id=n["run_id"])
        self.assertLessEqual(len(control.runs(a)["lines"][0]), 4000)
        self.assertEqual(len(control.runs(dict(a, view="full"))["lines"][0]), 8000)
        self.assertNotIn("prompt", control.runs(dict(self.key, node_id="large"))["runs"][0])

    def test_route_allows_only_exact_local_commands(self):
        self.assertEqual(control.route("auto", "git diff --stat"), "shell")
        self.assertEqual(control.route("auto", "git diff --stat && echo extra"), "deepseek")
        self.assertEqual(control.route("codex", "git diff --stat"), "codex")

    def test_kimi_usage_validates_session_and_counts_cache_once(self):
        sid = "session_" + "a"*36
        p = self.root/"kimi"/"wd"/sid
        (p/"agents/main").mkdir(parents=True)
        (p/"state.json").write_text(json.dumps({"cwd":str(self.root), "id":sid}))
        event = dict(type="usage.record", model="Kimi", usage=dict(inputOther=5,
                     inputCacheRead=3, inputCacheCreation=2, output=4))
        (p/"agents/main/wire.jsonl").write_text((json.dumps(event)+"\n")*2+"{")
        meter = usage.Meter("kimi","task")
        meter.observe("Resume this session: kimi -r "+sid)
        actual = meter.finish(self.root)
        self.assertEqual((actual["total_tokens"],actual["cached_tokens"]),(28,6))
        self.assertEqual(meter.finish(self.home)["source"], "estimated")
        self.assertIsNone(usage.Meter("shell","x").finish(self.home))

    def test_attempts_deduplicated_estimates_separate(self):
        n = dict(self.key, cli="kimi", node_id="a", run_id="a1", label="work",
                 usage=dict(source="actual",model="model",total_tokens=34,cached_tokens=17))
        e = dict(n,run_id="a2",usage=dict(source="estimated",model="model",total_tokens=12))
        for who in ("Codex","Antigravity"):
            result = rollup.aggregate(who,[n,n,e,dict(n,cli="shell",run_id="b")])
            self.assertEqual(result["actual_tokens"],34)
            self.assertEqual(result["estimated_tokens"],12)
            self.assertEqual(result["cached_tokens"],17)
            self.assertEqual(result["tasks"][0]["runs"],2)

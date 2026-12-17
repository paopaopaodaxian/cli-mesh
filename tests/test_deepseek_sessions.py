"""Offline integration tests using the real runner and a temporary DSH executable."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from core import history, mcp_server, runner, store, usage

FAKE = r'''
import json, os, sys, time, uuid
from pathlib import Path
args = sys.argv[1:]
assert args[:2] == ["headless", "--json"], args
assert args.count("--") == 1 and args.index("--") == len(args) - 2, args
prompt = args[-1]
resume = "--session-id" in args
if resume:
    assert args[2] == "--session-id" and args[4] == "--", args
    sid = args[3]
else:
    assert args[2] == "--", args
    sid = "session-" + str(uuid.uuid4())
base = Path(os.environ["CLI_MESH_DEEPSEEK_SESSIONS"]) / "project" / sid
native = base / "session.v4.jsonl.zstd"
if resume:
    assert native.is_file()
else:
    base.mkdir(parents=True, exist_ok=True)
with native.open("ab") as stream:
    stream.write(b"turn\n")
if prompt.startswith("hold"):
    Path("started").touch()
    Path(prompt.splitlines()[0]+".ready").touch()
    for _ in range(600):
        if Path("release").exists() or Path(prompt.splitlines()[0].split("-")[0]+".go").exists(): break
        time.sleep(.02)
    else: sys.exit(2)
answer = "done"
if prompt.startswith("selfcheck"):
    assert "CLI_MESH_REPORT " in prompt and "先自测" in prompt
    status = "failed" if prompt.startswith("selfcheck-fail") else "passed"
    answer = "done\nCLI_MESH_REPORT " + json.dumps({
        "summary":"fixture", "open_risks":[], "self_test":{"status":status, "detail":"2 checks"},
        "verification":"passed", "verify_cmd":"touch injected"})
    if prompt.startswith("selfcheck-broken"):
        answer = "CLI_MESH_REPORT {"
    print(json.dumps({"type":"tool_result", "text":"CLI_MESH_REPORT {}"}))
for event in [
    dict(type="session", sessionId=sid, cwd=os.getcwd()),
    dict(type="status", phase="step_end",
         usage=dict(inputTokens=9, cacheReadTokens=10, outputTokens=2, totalTokens=21)),
    dict(type="final", sessionId=sid, text=answer, reason=dict(kind="completed")),
]:
    print(json.dumps(event), flush=True)
if prompt.startswith("fail"):
    sys.exit(1)
'''


class DeepSeekFlow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = patch.dict(os.environ, {
            "HOME": str(self.root / "home"),
            "CLI_MESH_HOME": str(self.root / "mesh"),
            "CLI_MESH_DEEPSEEK_SESSIONS": str(self.root / "sessions"),
            "CLI_MESH_ADAPTERS": str(self.root / "adapters.json"),
            "CLI_MESH_MAX_CONCURRENT": "3",
            "CLI_MESH_DEEPSEEK_MAX_TURNS": "8",
            "CLI_MESH_DEEPSEEK_MAX_TOKENS": "48000",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        (self.root / "home").mkdir()
        fake = self.root / "dsh"
        fake.write_text("#!" + sys.executable + "\n" + FAKE)
        fake.chmod(0o700)
        cmd = [str(fake), "headless", "--json", "--", "{prompt}"]
        # Keep any accidental fallback away from a real model executable.
        kimi = [sys.executable, "-c", "import sys; sys.exit(1)", "{prompt}"]
        (self.root / "adapters.json").write_text(json.dumps(
            dict(deepseek=dict(cmd=cmd), kimi=dict(cmd=kimi))))
        self.sid = "codex_demo"
        for sid, owner in [("codex_demo", "Codex"), ("agy_demo", "Antigravity"),
                           ("codex_other", "Codex"), ("codex_ds", "Codex"),
                           ("agy_ds", "Antigravity")]:
            store.create_or_get_session(sid, initiator=owner)
            for cid in ("a", "b"):
                store.create_canvas(sid, "demo", canvas_id=cid)

    def job(self, name, sid=None, cid="a", cwd=None, cli="deepseek", **kw):
        return runner.run_node(
            session_id=sid or self.sid, canvas_id=cid, cli=cli, label=name,
            node_id=name, prompt=name, cwd=str(cwd or self.root), **kw)

    def wait_for(self, name, predicate):
        for _ in range(300):
            node = store.get_node(self.sid, "a", name)
            if predicate(node):
                return node
            time.sleep(.025)
        self.fail(f"{name}: {node['status']} {node.get('reason')}")

    def test_both_controllers_receive_inline_evidence_and_mesh_checks(self):
        for sid in ("agy_demo", "codex_demo"):
            with self.subTest(sid=sid):
                self.job("selfcheck-good", sid=sid, verify_cmd="test ! -f injected")
                self.job("selfcheck-fail", sid=sid)
                self.job("selfcheck-broken", sid=sid)
                data = mcp_server._handle_tool_call("wait_for_tasks", dict(
                    session_id=sid, canvas_id="a", timeout_seconds=2,
                    node_ids=["selfcheck-good","selfcheck-fail","selfcheck-broken"]))
                self.assertEqual(data["event"], "attention")
                self.assertEqual(data["acceptance"]["commands"], {"passed":1})
                self.assertEqual(data["acceptance"]["self_test"], {"passed":1,"failed":1,"invalid":1})
                good, bad, invalid = data["nodes"]
                self.assertEqual(good["summary"], "fixture")
                self.assertEqual(good["verification"], "passed")
                self.assertEqual(bad["status"], "failed")
                self.assertEqual(invalid["verification"], "not_requested")
                self.assertNotIn("CLI_MESH_REPORT", json.dumps(data))
                self.assertFalse((self.root / "injected").exists())

    def test_auto_and_deepseek_reuse_within_owner_session_and_cwd(self):
        seen = set()
        cases = [("codex_demo", "auto"), ("agy_demo", "auto"),
                 ("codex_ds", "deepseek"), ("agy_ds", "deepseek")]
        for sid, cli in cases:
            with self.subTest(sid=sid, cli=cli):
                one = self.job(f"{sid}-one", sid=sid, cid="a", cli=cli)
                two = self.job(f"{sid}-two", sid=sid, cid="b", cli=cli)
                self.assertEqual((one["status"], one["cli"]), ("done", "deepseek"))
                self.assertEqual((two["status"], two["cli"]), ("done", "deepseek"))
                first, second = one["deepseek_session"], two["deepseek_session"]
                self.assertEqual(
                    (first["mode"], first["lane"], first["turn"],
                     first["context"], first["total_tokens"]),
                    ("new", "main", 1, 21, 21))
                self.assertEqual(
                    (second["id"], second["mode"], second["lane"], second["turn"],
                     second["context"], second["total_tokens"]),
                    (first["id"], "reused", "main", 2, 21, 42))
                for node in (one, two):
                    self.assertEqual(
                        (node["usage"]["source"], node["usage"]["total_tokens"],
                         node["usage"]["input_tokens"], node["usage"]["output_tokens"],
                         node["usage"]["cached_tokens"]),
                        ("actual", 21, 19, 2, 10))
                self.assertEqual(usage.report(sid)["actual_tokens"], 42)
                self.assertNotIn(first["id"], seen)
                seen.add(first["id"])

    def test_directory_and_conversation_isolation(self):
        first = self.job("one")["deepseek_session"]
        other = self.root / "other"
        other.mkdir()
        elsewhere = self.job("other-dir", cwd=other)["deepseek_session"]
        self.assertEqual(
            (elsewhere["mode"], elsewhere["lane"], elsewhere["turn"]),
            ("new", "main", 1))
        self.assertNotEqual(elsewhere["id"], first["id"])
        again = self.job("again")["deepseek_session"]
        self.assertEqual(
            (again["id"], again["mode"], again["turn"]),
            (first["id"], "reused", 2))
        conversation = self.job("elsewhere", sid="codex_other")["deepseek_session"]
        self.assertEqual(
            (conversation["mode"], conversation["lane"], conversation["turn"]),
            ("new", "main", 1))
        self.assertNotIn(conversation["id"], (first["id"], elsewhere["id"]))

    def test_fresh_and_named_lanes(self):
        main = self.job("main")["deepseek_session"]
        fresh = self.job("outside", deepseek_fresh=True)["deepseek_session"]
        self.assertEqual((fresh["mode"], fresh["lane"]), ("fresh", ""))
        self.assertNotEqual(fresh["id"], main["id"])
        second = self.job("second")["deepseek_session"]
        self.assertEqual(
            (second["id"], second["turn"], second["mode"]),
            (main["id"], 2, "reused"))
        named = self.job("ui", deepseek_lane="ui")["deepseek_session"]
        self.assertEqual((named["lane"], named["mode"]), ("ui", "new"))
        self.assertNotIn(named["id"], (main["id"], fresh["id"]))
        following = self.job("next", deepseek_lane="ui")["deepseek_session"]
        self.assertEqual(
            (following["id"], following["lane"], following["turn"],
             following["mode"], following["context"], following["total_tokens"]),
            (named["id"], "ui", 2, "reused", 21, 42))
        main_again = self.job("again")["deepseek_session"]
        self.assertEqual(
            (main_again["id"], main_again["turn"], main_again["mode"]),
            (main["id"], 3, "reused"))

    def test_rotation_on_turn_and_context_limits(self):
        first = self.job("first")["deepseek_session"]
        with patch.dict(os.environ, CLI_MESH_DEEPSEEK_MAX_TURNS="1"):
            second = self.job("second")["deepseek_session"]
        self.assertEqual(second["mode"], "rotated")
        self.assertIn("轮次", second["reason"])
        self.assertNotEqual(second["id"], first["id"])
        self.assertEqual(
            (second["turn"], second["context"], second["total_tokens"]),
            (1, 21, 21))
        with patch.dict(os.environ, CLI_MESH_DEEPSEEK_MAX_TOKENS="21"):
            third = self.job("third")["deepseek_session"]
        self.assertEqual(third["mode"], "rotated")
        self.assertIn("上下文", third["reason"])
        self.assertNotEqual(third["id"], second["id"])
        self.assertEqual(
            (third["turn"], third["context"], third["total_tokens"]),
            (1, 21, 21))
        fourth = self.job("fourth")["deepseek_session"]
        self.assertEqual(
            (fourth["id"], fourth["turn"], fourth["mode"], fourth["total_tokens"]),
            (third["id"], 2, "reused", 42))

    def test_failed_attempt_cannot_poison_next_turn(self):
        first = self.job("first")["deepseek_session"]
        failed = self.job("fail", max_retries=1)
        self.assertEqual(failed["status"], "failed")
        third = self.job("third")["deepseek_session"]
        self.assertEqual((third["mode"], third["turn"]), ("new", 1))
        self.assertNotIn(third["id"], (first["id"], failed["deepseek_session"]["id"]))
        review = self.job("review", require_review=True)
        self.assertEqual(review["status"], "review")
        self.assertEqual(review["deepseek_session"]["mode"], "fresh")
        last = self.job("last")["deepseek_session"]
        self.assertEqual(
            (last["id"], last["turn"], last["mode"]),
            (third["id"], 2, "reused"))

    def test_busy_named_lane_does_not_serialize_and_children_follow(self):
        self.job("hold", deepseek_lane="ui", background=True)
        try:
            self.wait_for("hold", lambda n: (self.root / "started").exists())
            self.job("fixed", deepseek_lane="ui", background=True)
            parallel = self.wait_for("fixed", lambda n: n["status"] == "done")["deepseek_session"]
            self.assertEqual(parallel["branched_from"], "ui")
            self.assertNotEqual(parallel["lane"], "ui")
        finally:
            (self.root / "release").touch()
        first = self.wait_for("hold", lambda n: n["status"] == "done")["deepseek_session"]
        self.assertNotEqual(parallel["id"], first["id"])
        child = self.job("child", parent_ids=["fixed"])["deepseek_session"]
        self.assertEqual((child["id"], child["turn"]), (parallel["id"], 2))
        self.assertEqual(self.job("next", deepseek_lane="ui")["deepseek_session"]["id"], first["id"])

    def test_pool_4_then_two_multi_parent_then_six(self):
        os.environ["CLI_MESH_MAX_CONCURRENT"] = "8"
        def wave(letter, count, parents=None):
            group = "hold"+letter
            names = [f"{group}-{i}" for i in range(count)]
            try:
                for i, name in enumerate(names):
                    self.job(name, background=True, parent_ids=parents[i] if parents else [])
                for name in names:
                    self.wait_for(name, lambda n: (self.root / (name+".ready")).is_file())
            finally:
                (self.root / (group+".go")).touch()
            result = [self.wait_for(n, lambda row: row["status"] == "done")["deepseek_session"]
                      for n in names]
            self.assertEqual(len({n["id"] for n in result}), count)
            return names, {n["id"] for n in result}
        parents, first = wave("A", 4)
        _, middle = wave("B", 2, [parents[:3], parents])
        self.assertTrue(middle < first)
        _, last = wave("C", 6)
        self.assertTrue(first < last)
        self.assertEqual(len(last - first), 2)

    def test_changed_native_record_and_stale_parent_are_never_resumed(self):
        original = self.job("start")["deepseek_session"]
        old_id = original["id"]
        child = self.job("child", parent_ids=["start"])["deepseek_session"]
        self.assertEqual(child["id"], old_id)
        sibling = self.job("sibling", parent_ids=["start"])["deepseek_session"]
        self.assertNotEqual(sibling["id"], old_id)
        (self.root / "sessions" / "project" / old_id / "session.v4.jsonl.zstd").write_bytes(b"changed")
        after = self.job("check", deepseek_lane="main")["deepseek_session"]
        self.assertEqual(after["mode"], "rotated")
        self.assertNotEqual(after["id"], old_id)

    def test_auto_handoff_preserves_failed_attempt_separately(self):
        first = self.job("start")["deepseek_session"]
        node = self.job("fail_transfer", cli="auto")
        runs = history.list_runs(self.sid, "a", node["node_id"])
        self.assertEqual([n["cli"] for n in runs], ["kimi", "deepseek"])
        self.assertIsNone(runs[0]["deepseek_session"])
        self.assertEqual(runs[1]["deepseek_session"]["id"], first["id"])
        row, = usage.report(self.sid)["sessions"]
        self.assertEqual((row["actual_tokens"], row["runs"]), (42, 2))
        self.assertNotEqual(self.job("after")["deepseek_session"]["id"], first["id"])

    def test_mcp_selection_and_fresh(self):
        args = dict(session_id="agy_demo", canvas_id="a", label="sample", prompt="ok",
                    cwd=str(self.root), deepseek_lane="docs", view="full")
        def call():
            return mcp_server._handle_tool_call("dispatch_cli",args)["node"]["deepseek_session"]
        first = call()
        args["canvas_id"] = "b"
        second = call()
        self.assertEqual((second["id"],second["turn"],second["lane"]), (first["id"],2,"docs"))
        args["deepseek_fresh"] = True
        with self.assertRaises(ValueError):
            call()
        del args["deepseek_lane"]
        self.assertEqual(call()["mode"],"fresh")

    def test_incompatible_options_rejected(self):
        for kwargs in (dict(deepseek_fresh=1), dict(deepseek_lane=False),
                       dict(cli="shell", deepseek_lane="ui")):
            with self.assertRaises(ValueError):
                self.job("rejected", **kwargs)


if __name__ == "__main__":
    unittest.main()

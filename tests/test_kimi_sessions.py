"""Offline integration tests using the real scheduler and a temporary Kimi executable."""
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
prompt = args[args.index("-p")+1]
sid = args[args.index("--session")+1] if "--session" in args else "session_"+str(uuid.uuid4())
base = Path(os.environ["CLI_MESH_KIMI_SESSIONS"])/"project"/sid
if "--session" in args:
    assert (base/"state.json").is_file()
else:
    (base/"agents/main").mkdir(parents=True)
    (base/"state.json").write_text(json.dumps(dict(id=sid,cwd=os.getcwd())))
if prompt.startswith("hold"):
    Path("started").touch()
    for _ in range(300):
        if Path("release").exists(): break
        time.sleep(.02)
    else: sys.exit(2)
with (base/"agents/main/wire.jsonl").open("a") as stream:
    for item in [dict(type="turn.prompt", time=time.time_ns()//1000000, input=[dict(type="text", text=prompt)]),
                 dict(type="usage.record",model="test",usage=dict(inputOther=12,inputCacheRead=30,output=5)),
                 dict(type="token_counting.measured", tokens=123)]:
        print(json.dumps(item), file=stream)
print("To resume this session: kimi -r "+sid)
if prompt.startswith("fail"): sys.exit(1)
'''


class KimiFlow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = patch.dict(os.environ, {
            "CLI_MESH_HOME": str(self.root / "mesh"),
            "CLI_MESH_KIMI_SESSIONS": str(self.root / "sessions"),
            "CLI_MESH_ADAPTERS": str(self.root / "adapters.json"),
            "CLI_MESH_MAX_CONCURRENT":"3",
            "CLI_MESH_KIMI_MAX_TURNS":"8", "CLI_MESH_KIMI_MAX_TOKENS":"48000"})
        self.env.start()
        self.addCleanup(self.env.stop)
        fake = self.root / "kimi"
        fake.write_text("#!" + sys.executable + "\n" + FAKE)
        fake.chmod(0o700)
        cmd = [str(fake), "-p", "{prompt}", "--output-format", "text"]
        (self.root/"adapters.json").write_text(json.dumps(dict(kimi=dict(cmd=cmd))))
        self.sid = "codex_demo"
        for sid, owner in [(self.sid,"Codex"), ("agy_demo","agy"), ("codex_other","Codex")]:
            store.create_or_get_session(sid, initiator=owner)
            for cid in ("a","b"):
                store.create_canvas(sid, "demo", canvas_id=cid)

    def job(self, name, sid=None, cid="a", cwd=None, **kw):
        args = dict(session_id=sid or self.sid, canvas_id=cid, cli="kimi", label=name,
                    node_id=name, prompt=name, cwd=str(cwd or self.root), view="full")
        return mcp_server._handle_tool_call("dispatch_cli", dict(args, **kw))["node"]

    def test_scoped_across_canvases_and_controllers(self):
        seen = set()
        for sid in (self.sid, "agy_demo", "codex_other"):
            one = self.job("one", sid=sid)
            two = self.job("two", sid=sid, cid="b", cli="kimi")
            self.assertNotEqual(one["run_id"],two["run_id"])
            first,second = [n["kimi_session"] for n in (one,two)]
            self.assertEqual((second["id"],second["turn"],second["mode"]), (first["id"],2,"reused"))
            self.assertNotIn(first["id"],seen)
            seen.add(first["id"])
            self.assertEqual(usage.report(sid,"b")["actual_tokens"],47)
        other = self.root/"other"
        other.mkdir()
        self.assertNotIn(self.job("third",cwd=other)["kimi_session"]["id"],seen)

    def test_fresh_and_rerun_preserve_lane_and_history(self):
        session = self.job("first")["kimi_session"]
        fresh = self.job("outside",kimi_fresh=True)
        rerun = runner.rerun_node(self.sid, "a", "first", blocking=True)
        for n in (fresh,rerun):
            self.assertEqual(n["kimi_session"]["mode"], "fresh")
            self.assertNotEqual(n["kimi_session"]["id"],session["id"])
        self.assertEqual(self.job("second")["kimi_session"]["id"],session["id"])
        self.assertEqual(len(history.list_runs(self.sid,"a","first")),2)
        self.assertEqual(usage.report(self.sid,"a")["actual_tokens"],4*47)

    def test_rotation_and_stale_wire(self):
        self.job("first")
        with patch.dict(os.environ,CLI_MESH_KIMI_MAX_TURNS="1"):
            second=self.job("second")
            self.assertEqual(second["kimi_session"]["mode"],"rotated")
            self.assertIn("first · 已完成",second["executed_command"])
        with patch.dict(os.environ,CLI_MESH_KIMI_MAX_TOKENS="123"):
            third=self.job("third")["kimi_session"]
            self.assertIn("上下文",third["reason"])
        path=usage._wire(third["id"], self.root)
        with path.open("a") as f:
            f.write('{}\n')
        fourth=self.job("fourth")["kimi_session"]
        self.assertEqual(fourth["mode"],"rotated")
        self.assertNotEqual(fourth["id"],third["id"])
        usage._wire(fourth["id"],self.root).unlink()
        self.assertEqual(self.job("fifth")["kimi_session"]["mode"],"rotated")

    def test_failed_attempt_cannot_poison_next_turn(self):
        self.job("first")
        self.assertEqual(self.job("fail",max_retries=1)["kimi_session"]["mode"],"fresh")
        self.assertEqual(self.job("third")["kimi_session"]["mode"],"new")
        self.assertEqual(self.job("review",require_review=True)["kimi_session"]["mode"],"fresh")
        self.assertEqual(self.job("last")["kimi_session"]["turn"],2)

    def wait_for(self, name, predicate):
        for _ in range(250):
            n = store.get_node(self.sid,"a",name)
            if predicate(n):
                return n
            time.sleep(.025)
        self.fail(f"{name}: {n['status']} {n.get('reason')}")

    def test_parallel_split_and_explicit_lane_wait(self):
        self.job("hold",background=True)
        try:
            self.wait_for("hold",lambda n:(self.root/"started").exists())
            self.job("fixed",kimi_lane="main",background=True)
            self.wait_for("fixed",lambda n:n["reason"]=="等待 Kimi 工作线")
            parallel = self.job("parallel")["kimi_session"]
            self.assertEqual(parallel["lane"],"auto-2")
        finally:
            (self.root/"release").touch()
        first, fixed = [self.wait_for(k,lambda n:n["status"]=="done")["kimi_session"]
                        for k in ("hold","fixed")]
        self.assertEqual(first["id"],fixed["id"])
        self.assertNotEqual(parallel["id"],first["id"])
        child = self.job("child", parent_ids=["parallel"])["kimi_session"]
        self.assertEqual(parallel["id"],child["id"])
        named = self.job("ui",kimi_lane="ui")["kimi_session"]
        self.assertNotIn(named["id"],(first["id"],parallel["id"]))
        self.assertEqual(named["id"],self.job("next",kimi_lane="ui")["kimi_session"]["id"])
        self.assertEqual(named["id"],self.job("inherit",parent_ids=["next"])["kimi_session"]["id"])

    def test_stale_or_forged_footer_does_not_attach(self):
        first = self.job("one")
        meter = usage.Meter("kimi", "different task", strict=True)
        meter.observe("To resume this session: kimi -r " + first["kimi_session"]["id"])
        self.assertEqual(meter.finish(self.root)["source"], "estimated")
        self.assertIsNone(meter.end)

    def test_incompatible_options_rejected(self):
        for kwargs in (dict(kimi_fresh=1),dict(kimi_lane=False),dict(cli="shell",kimi_lane="ui")):
            with self.assertRaises(ValueError):
                self.job("rejected",**kwargs)

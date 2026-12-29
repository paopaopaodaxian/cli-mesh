"""Exercise the 0.13 controller path without sending anything to a model."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from core import mcp_server, store, usage, control, runner, native_usage


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name)
        self.key = dict(session_id="codex_demo", canvas_id="main")
        env = patch.dict(os.environ, CLI_MESH_HOME=str(root/"data"),
                         CLI_MESH_ADAPTERS=str(root/"adapters.json"),
                         CLI_MESH_MAX_CONCURRENT="8")
        env.start()
        self.addCleanup(env.stop)
        store.create_or_get_session("codex_demo", "Demo", "codex")
        store.create_canvas("codex_demo", "Demo", canvas_id="main")
        self.call = mcp_server._handle_tool_call

    def fake(self, name, body):
        script = self.root/name
        script.write_text("#!" + sys.executable + "\n" + body)
        script.chmod(0o700)
        adapter = [str(script), "exec", "-s", "workspace-write", "{prompt}"] if name == 'codex' else [str(script), "{prompt}"]
        (self.root/"adapters.json").write_text(json.dumps({name:{"cmd":adapter}}))

    def dispatch(self, cli, task_type, **kw):
        return self.call("dispatch_cli", dict(self.key, cli=cli, task_type=task_type,
                         cwd=str(self.root), label="trial", node_id="n", **kw))["node"]

    def wait(self, *ids):
        return self.call("wait_for_tasks", dict(self.key, node_ids=list(ids), timeout_seconds=20))

    def test_reconnected_discussion_completes_once(self):
        self.fake("codex", """
import json
print(json.dumps(dict(type="error",message="Reconnecting... 2/5 (request timed out)")))
print(json.dumps(dict(type="item.completed",item=dict(type="agent_message",text="review complete"))))
print(json.dumps(dict(type="turn.completed",usage=dict(input_tokens=30,cached_input_tokens=10,output_tokens=20))))
""")
        node = self.dispatch("codex", "discussion", prompt="review", max_retries=1)
        self.assertEqual(node["status"], "done")
        self.assertEqual(node["attempt"], 1)
        result = self.wait("n")
        self.assertEqual(result["nodes"][0]["delivery"]["answer"], "review complete")
        self.assertEqual(result["acceptance"]["focus"], [])

    def test_codex_long_answer_without_tool_context(self):
        self.fake("codex", '''
import sys,json
assert "--json" in sys.argv and "read-only" in sys.argv
assert "交付前先自测" not in sys.argv[-1]
for kind, text in [("reasoning","secret"),("agent_message","方案"*7500+"结束")]:
    print(json.dumps(dict(type="item.completed",item=dict(type=kind,text=text))))
print(json.dumps(dict(type="turn.completed",usage=dict(input_tokens=30,cached_input_tokens=10,output_tokens=20))))
''')
        node = self.dispatch("codex", "discussion", prompt="compare")
        self.assertEqual(node["status"], "done", node)
        result = self.wait("n")
        self.assertEqual(result["acceptance"]["focus"], [])
        self.assertEqual(result["acceptance"]["self_test"], {})
        self.assertNotIn("secret", str(result))
        self.assertEqual(result["nodes"][0]["delivery"]["answer"], "方案"*7500+"结束")
        self.assertEqual(store.get_node("codex_demo", "main", "n")["usage"]["total_tokens"], 50)
        self.assertNotIn("self_test", node)

    def test_kimi_verified_current_turn_only(self):
        sid = "session_11111111-1111-1111-1111-111111111111"
        folder = self.root/"sessions"/"proj"/sid
        wire = folder/"agents/main/wire.jsonl"
        wire.parent.mkdir(parents=True)
        (folder/"state.json").write_text(json.dumps(dict(id=sid,cwd=str(self.root))))
        events = [dict(type="turn.prompt",time=int(time.time()*1000),input=[dict(type="text",text="compare")])]
        for typ, details in [("step.begin",{}),("content.part",{"part":{"type":"think","think":"secret"}}),
                ("content.part",{"part":{"type":"text","text":"intermediate"}}),("step.end",{"finishReason":"tool_use"}),
                ("step.begin",{}),("content.part",{"part":{"type":"text","text":"answer"}}),("step.end",{"finishReason":"end_turn"})]:
            events.append(dict(type="context.append_loop_event",event=dict(type=typ,**details)))
        events.append(dict(type="usage.record",usage=dict(inputOther=5,output=3)))
        wire.write_text("".join(json.dumps(e)+"\n" for e in events))
        for prompt, expected in [("compare","answer"),("wrong","")]:
            meter=usage.Meter("kimi",prompt,strict=True)
            usage._kimi(sid,self.root,self.root/"sessions",meter)
            self.assertEqual(meter.answer,expected)

    def test_discussion_invalid_preflight_no_partial_submit(self):
        for bad in (dict(cli="shell"),dict(artifacts=["out"]),dict(verify_cmd=":"),dict(risk_level="max")):
            with self.assertRaises(ValueError):
                self.call("dispatch_batch", dict(self.key,cwd=str(self.root),tasks=[
                    dict(node_id="first",label="first",cli="shell",prompt="touch bad"),
                    dict(node_id="bad",label="bad",prompt="review",task_type="discussion",**bad)]))
        self.assertFalse((self.root/"bad").exists())

    def test_no_answer_is_not_success(self):
        self.fake("deepseek", 'print("just a log")')
        n = self.dispatch("deepseek","discussion",prompt="compare")
        self.assertEqual(n["status"], "failed")
        self.assertEqual(n["delivery"]["answer"], "")

    def test_bugfix_uses_real_dirty_baseline_and_independent_check(self):
        self.fake("deepseek", '''
import os,json,pathlib
p=pathlib.Path
p("fix").write_text("new\\n")
p(os.environ["CLI_MESH_RESULT"]).write_text(json.dumps(dict(
  details=dict(cause="cause",fix="fix",regression="test",foo="bad"),
  verification="passed",diff="forged",self_test=dict(status="passed",detail="claimed"))))
''')
        (self.root/"fix").write_text("dirty\n")
        n=self.dispatch("deepseek","bugfix",risk_level="high",prompt="fix",artifacts=["fix"],verify_cmd="exit 7")
        self.assertEqual(n["status"],"failed")
        self.assertEqual(n["delivery"]["verify_exit_code"],7)
        self.assertEqual(n["delivery"]["reported"]["cause"],"cause")
        self.assertNotIn("foo",n["delivery"]["reported"])
        self.assertIn("-dirty",n["delivery"]["evidence"]["diff"])
        self.assertNotIn("forged",str(n))
        self.assertEqual(self.wait("n")["event"],"attention")

    def test_high_risk_focus_and_prior_attempt(self):
        n=self.dispatch("shell","code",risk_level="high",prompt="echo ok >> file",artifacts=["file"],verify_cmd="grep -q ok file")
        self.assertEqual(n["status"],"done",n)
        self.assertIn("high_risk",self.wait("n")["acceptance"]["focus"][0]["reasons"])
        rerun=runner.rerun_node("codex_demo","main","n")
        self.assertEqual(rerun["risk_level"],"high")
        r=control.runs(dict(self.key,node_id="n",run_id=n["run_id"],view="delivery"))
        self.assertNotIn("log",r)
        self.assertEqual(r["delivery"],n["delivery"])
        self.assertNotEqual(rerun["run_id"],n["run_id"])

    def test_eight_simultaneous_writers_have_separate_evidence(self):
        self.fake("deepseek", '''
import os,json,time
from pathlib import Path
key=os.environ["CLI_MESH_NODE_ID"]
Path(key+".signal").touch()
deadline=time.monotonic()+10
while len(list(Path(".").glob("*.signal")))<8:
    if time.monotonic()>deadline: raise RuntimeError()
    time.sleep(.03)
Path(key).write_text(key+"x"*3100)
Path(os.environ["CLI_MESH_RESULT"]).write_text(json.dumps(dict(
    details=dict(pages="A",interactions="B",tests="C",locations="D",edits="E"),
    self_test=dict(status="passed",detail="checked"))))
''')
        tasks=[dict(node_id=f"out{i}", label="output",prompt="write",artifacts=[f"out{i}"],
            verify_cmd=f"test -s out{i}",task_type="document" if i%2 else "prototype") for i in range(8)]
        batch=self.call("dispatch_batch",dict(self.key,cli="deepseek",tasks=tasks,cwd=str(self.root)))
        self.assertEqual(batch["errors"],[])
        result=self.wait(*batch["node_ids"])
        self.assertEqual(result["acceptance"]["commands"],{"passed":8})
        self.assertEqual(result["acceptance"]["focus"],[])
        for item in result["nodes"]:
            ev=item["delivery"]["evidence"]
            self.assertTrue(ev["more"])
            self.assertEqual([f["path"] for f in ev["files"]],[item["node_id"]])
            detail=control.runs(dict(self.key,node_id=item["node_id"],view="delivery"))
            self.assertGreater(len(detail["delivery"]["evidence"]["diff"]),3100)

    def test_codex_cache_diagnostics_use_only_incremental_samples(self):
        sample = self.root / "native.jsonl"
        sample.write_text("".join(json.dumps({"type":"token_usage_record","payload":{"usage":{
            "input_tokens":100,"cached_input_tokens":cached,"output_tokens":10,"total_tokens":110
        }}})+"\n" for cached in [0,90]))
        result = native_usage.read("Codex", sample, diagnostics=True)
        self.assertEqual(result["cache_stats"],dict(requests=2, cold_requests=1,
                                                    cold_input_tokens=100, max_context=100))
        self.assertEqual(result["total_tokens"],220)

    def test_typed_batch_preserves_conflict_guard(self):
        with self.assertRaisesRegex(ValueError,"冲突"):
            self.call("dispatch_batch", dict(self.key, cwd=str(self.root), tasks=[
                dict(node_id=name, cli="shell", label=name, prompt="echo hi > same", task_type="code",
                     artifacts=["same"]) for name in ("a","b")]))
        self.assertFalse((self.root/"same").exists())

    def test_verify_cannot_silently_mutate_delivery(self):
        n=self.dispatch("shell","code",prompt="echo original > out",artifacts=["out"],
                        verify_cmd="echo changed > out")
        self.assertEqual(n["status"],"failed")
        self.assertEqual(n["verification"],"failed")

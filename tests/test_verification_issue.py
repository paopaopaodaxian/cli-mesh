"""Verifier side effects must not resubmit an already delivered edit."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from core import brief, checks, history, mcp_server, recheck, runner, store


class VerificationIssueTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = patch.dict(os.environ, CLI_MESH_HOME=str(self.root/"mesh"),
                         CLI_MESH_ADAPTERS=str(self.root/"adapters.json"))
        env.start()
        self.addCleanup(env.stop)
        self.key = ("agy_sample", "main", "review")
        store.create_or_get_session(self.key[0], "Review", "agy")
        store.create_canvas(self.key[0], "Demo", canvas_id="main")
        def adapter(code):
            return dict(cmd=[sys.executable, "-c", code, "{prompt}"])
        write = "from pathlib import Path; Path('page.html').write_text('17:25'); Path('map').write_text('ok')"
        (self.root/"adapters.json").write_text(json.dumps(dict(
            deepseek=adapter(write), kimi=adapter("open('unexpected','w').close()"))))

    def generate(self, cmd="echo 17:27 > page.html", **options):
        node = runner.run_node(*self.key[:2], "auto", "评审页", "build", cwd=str(self.root),
                               node_id="review", artifacts=["page.html","map"],
                               verify_cmd=cmd, max_retries=2, **options)
        self.args = dict(session_id=self.key[0], canvas_id="main", node_id="review", run_id=node["run_id"])
        self.assertEqual((node["status"], node["cli"], node["attempt"]), ("failed","deepseek",1))
        self.assertEqual(len(history.list_runs(*self.key)), 1)
        self.assertFalse((self.root/"unexpected").exists())
        return node

    def call(self, action, **kw):
        return mcp_server._handle_tool_call("recheck_artifacts",dict(self.args,action=action,**kw))

    def test_mutation_not_counted_as_pass(self):
        n = self.generate(task_type="prototype")
        self.assertEqual(n["verify_exit_code"],0)
        change = n["verification_issue"]["changes"]
        self.assertEqual(list(change),["page.html"])
        self.assertNotEqual(change["page.html"]["before"],change["page.html"]["after"])
        for receipt in brief.RECEIPTS:
            r = brief.acceptance([n],["review"],"attention",receipt)
            self.assertEqual(r["acceptance"]["commands"],{"invalid":1})
            self.assertIn("artifacts_changed",r["acceptance"]["focus"][0]["reasons"])
            self.assertEqual(r["nodes"][0]["recovery"]["action"],"verify")

    def test_changed_and_nonzero(self):
        self.assertEqual(self.generate("echo changed > page.html; exit 7")["verify_exit_code"],7)

    def test_missing_verifier(self):
        n = self.generate("command_that_is_missing_1221")
        self.assertEqual(n["verification_issue"]["kind"],"verifier_unavailable")

    def test_verifier_timeout(self):
        n = self.generate("sleep 3",idle_timeout=1)
        self.assertEqual(n["verification_issue"]["kind"],"verifier_timeout")

    def test_partial_keeps_dependencies_blocked_until_confirmed(self):
        n = self.generate(task_type="prototype")
        log = store.read_logs(*self.key)
        proof = self.call("verify",verify_cmd="grep -q 17:27 page.html && grep -q ok map")
        self.assertEqual(self.call("preview")["evidence"][0]["fingerprint"], proof["fingerprint"])
        args = dict(fingerprint=proof["fingerprint"])
        self.call("partial",reason="只验证内容，联动待核对",**args)
        partial = store.get_node(*self.key)
        self.assertEqual(brief.node(partial)["coverage"],"partial")
        def child(name):
            return runner.run_node(*self.key[:2],"shell",name,"true",cwd=str(self.root),
                                   parent_ids=["review"],node_id=name)["status"]
        self.assertEqual(child("before"),"blocked")
        with self.assertRaises(ValueError):
            self.call("confirm",reason="不能直接将部分通过改成完整通过",**args)
        final = self.call("verify",verify_cmd="grep -qx 17:27 page.html && grep -qx ok map")
        args = dict(fingerprint=final["fingerprint"])
        self.call("confirm",reason="核对两个文件及联动检查结果",**args)
        current = store.get_node(*self.key)
        self.assertEqual(current["verification"],"rechecked")
        self.assertEqual(current["recheck"]["original"]["reason"],n["reason"])
        self.assertEqual(current["recheck"]["original"]["partial_check"],partial["partial_check"])
        self.assertEqual(current["handoff"]["self_test"]["status"],"missing")
        self.assertEqual(current["run_id"],n["run_id"])
        self.assertEqual(store.read_logs(*self.key),log)
        self.assertEqual(child("after"),"done")
        with self.assertRaises(ValueError):
            self.call("confirm",reason="重复确认",**args)

    def test_invalid_evidence(self):
        n = self.generate()
        for cmd in ("", ":", n["verify_cmd"]):
            with self.assertRaises(ValueError):
                self.call("verify",verify_cmd=cmd)
        for cmd in ("exit 9","echo changed > page.html"):
            self.assertEqual(self.call("verify",verify_cmd=cmd)["proof_status"],"failed")
            self.assertEqual(self.call("preview")["evidence"],[])
        self.assertEqual(store.get_node(*self.key)["status"],"failed")
        # The browser-facing entry point must never accept a command.
        with self.assertRaises(ValueError):
            recheck.process(*self.key,dict(self.args,action="verify",verify_cmd="touch unexpected"))
        self.assertFalse((self.root/"unexpected").exists())

    def test_new_failure_does_not_reuse_prior_state(self):
        self.generate()
        (self.root/"map").write_text("manual change before new attempt")
        n = runner.rerun_node(*self.key, blocking=True)
        self.assertEqual(n["attempt"], 2)
        self.assertEqual(n["verification_issue"]["kind"],"artifacts_changed")
        self.assertNotEqual(n["run_id"],self.args["run_id"])
        old = history.list_runs(*self.key)[1]
        self.assertNotIn("recovery",brief.node(old))
        with self.assertRaises(ValueError):
            self.call("verify",verify_cmd="grep -q ok map")

    def test_stale_or_changed_scope(self):
        self.generate()
        proof = self.call("verify",verify_cmd="grep -q ok map")
        args = dict(reason="依据",fingerprint=proof["fingerprint"])
        for update in (dict(run_id="old"),dict(reason=""),dict(fingerprint="stale")):
            with self.assertRaises(ValueError):
                self.call("confirm",**dict(args,**update))
        (self.root/"map").write_text("new")
        with self.assertRaises(ValueError):
            self.call("confirm",**args)

    def test_legacy_and_review_boundary(self):
        self.generate()
        legacy = store.update_node(*self.key,verification_issue=None,reason="验收期间声明产物发生变化，需要重新核查")
        self.assertTrue(checks.can_recheck(legacy))
        for update in (dict(require_review=True),dict(workspace_mode="isolated"),dict(exit_code=1),
                       dict(resolution=dict(resolved=True)),dict(verification="passed")):
            self.assertFalse(checks.can_recheck(dict(legacy,**update)))

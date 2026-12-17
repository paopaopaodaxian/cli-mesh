import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import history, mcp_server, recheck, runner, store


class RecheckTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.cwd = base / "docs"
        self.cwd.mkdir()
        env = patch.dict(os.environ, CLI_MESH_HOME=str(base / "mesh"))
        env.start()
        self.addCleanup(env.stop)
        self.sid = "agy_demo"
        self.key = (self.sid, "work", "generate")
        store.create_or_get_session(self.sid, initiator="agy")
        store.create_canvas(self.sid, "Demo", canvas_id="work")
        self.old = self.job("generate", "mkdir -p html && echo first > html/page.html && echo ok > data.md",
                            artifacts=["page.html", "data.md"])
        self.data = dict(run_id=self.old["run_id"])

    def job(self, name, prompt, **kw):
        return runner.run_node(self.sid,"work","shell",name,prompt,node_id=name,
                               cwd=str(self.cwd),**kw)

    def inspect(self):
        return recheck.process(*self.key, self.data)

    def prepare(self):
        self.check = self.job("prove", "grep -q first html/page.html && echo html/page.html")
        return dict(self.data, action="confirm", reason="检查正文并核对路径",
                    fingerprint=self.inspect()["evidence"][0]["fingerprint"],
                    paths={"page.html":"html/page.html"})

    def test_missing_only_suggests(self):
        self.assertEqual(self.old["status"],"failed")
        self.assertEqual(self.old["artifact_check"]["candidates"],{"page.html":["html/page.html"]})
        self.job("unrelated","echo nothtml/page.html && echo missing html/page.html")
        self.job("failed","echo html/page.html && exit 1")
        self.assertEqual(self.inspect()["evidence"],[])
        self.assertEqual(store.get_node(*self.key)["status"],"failed")

    def test_confirm_via_mcp_and_keep_record(self):
        args = self.prepare()
        log = store.read_logs(*self.key)
        req = dict(args,session_id=self.sid,canvas_id="work",node_id="generate")
        result = mcp_server._handle_tool_call("recheck_artifacts",req)
        self.assertEqual(result["verification"],"rechecked")
        self.assertEqual(store.list_sessions()[0]["status"],"done")
        n = store.get_node(*self.key)
        self.assertEqual(n["run_id"],self.old["run_id"])
        self.assertEqual(n["recheck"]["original"]["artifact_check"],self.old["artifact_check"])
        self.assertEqual(n["recheck"]["evidence"]["run_id"],self.check["run_id"])
        self.assertEqual(n["handoff"]["changed_files"],["html/page.html","data.md"])
        self.assertIn("已复验通过", n["handoff"]["summary"])
        self.assertEqual(log,store.read_logs(*self.key))
        with self.assertRaises(ValueError):
            recheck.process(*self.key,args)
        self.assertEqual(self.job("use","true",parent_ids=["generate"])["status"],"done")
        later=runner.rerun_node(*self.key,blocking=True)
        self.assertIsNone(later["recheck"])
        self.assertEqual(history.list_runs(*self.key)[1]["recheck"],n["recheck"])

    def test_explicit_only_and_stale_file(self):
        args = self.prepare()
        for changes in (dict(reason=""),dict(paths={}),dict(paths={"page.html":"../page.html"}),
                        dict(run_id="stale"),dict(fingerprint="wrong")):
            with self.assertRaises(ValueError):
                recheck.process(*self.key,dict(args,**changes))
        (self.cwd/"html/page.html").write_text("changed")
        with self.assertRaises(ValueError):
            recheck.process(*self.key,args)

    def test_evidence_rerun_invalidates_confirmation(self):
        args = self.prepare()
        runner.rerun_node(self.sid,"work","prove",blocking=True)
        with self.assertRaises(ValueError):
            recheck.process(*self.key,args)

    def test_no_approval_or_verification_bypass(self):
        for change in (dict(require_review=True),dict(workspace_mode="isolated"),
                       dict(verify_exit_code=1),dict(exit_code=2),dict(timed_out=True)):
            store.update_node(*self.key,**change)
            with self.assertRaises(ValueError):
                self.inspect()
            store.update_node(*self.key, **{k:self.old.get(k) for k in change})

    def test_legacy_and_ambiguous(self):
        check = dict(self.old["artifact_check"])
        check.pop("candidates")
        store.update_node(*self.key,artifact_check=check)
        (self.cwd/"other").mkdir()
        (self.cwd/"other/page.html").write_text("not verified")
        args=self.prepare()
        self.assertEqual(len(self.inspect()["candidates"]["page.html"]),2)
        with self.assertRaises(ValueError):
            recheck.process(*self.key,dict(args,paths={"page.html":"other/page.html"}))

    def test_evidence_must_start_after_failure(self):
        self.prepare()
        folder = store._node_dir(self.sid, "work", "prove")
        inputs = folder / "deliveries" / self.check["run_id"] / "inputs.json"
        store.update_node(self.sid, "work", "prove", started_at=self.old["ended_at"])
        os.utime(inputs, (1, 1))
        self.assertEqual(self.inspect()["evidence"], [])

    def test_stale_or_linked_candidate(self):
        path=self.cwd/"html/page.html"
        os.utime(path,(1,1))
        self.job("prove","echo html/page.html")
        self.assertFalse(self.inspect()["evidence"])
        path.unlink()
        path.symlink_to(self.cwd/"data.md")
        self.assertFalse(self.inspect()["candidates"]["page.html"])

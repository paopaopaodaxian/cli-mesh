import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

from core import digest, history, issues, runner, server, store


class ResolutionTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.cwd = root.name
        env = patch.dict(os.environ, CLI_MESH_HOME=str(Path(root.name) / "mesh"))
        env.start()
        self.addCleanup(env.stop)
        self.sid = "agy_demo"
        self.key = (self.sid, "old", "fail")
        store.create_or_get_session(self.sid, "验收", "agy")
        store.create_canvas(self.sid, "原任务", canvas_id="old")
        self.original = runner.run_node(self.sid, "old", "shell", "旧任务", "echo original; exit 2",
                                        node_id="fail", cwd=self.cwd)
        store.create_canvas(self.sid, "新阶段", canvas_id="new")
        store.create_node(self.sid, "new", status="done", label="完成")
        path = store._canvas_dir(self.sid, "old") / "canvas.json"
        store._atomic_write_json(path, dict(store._read_json(path), updated_at="2001-01-01T00:00:00Z"))

    def data(self, action="resolve"):
        item = next(i for i in issues.listing(self.sid)["items"] if i["node_id"] == "fail")
        return dict(revision=item["revision"], action=action, note="单独验收已通过")

    def test_persistence_and_reopen_preserve_time_and_results(self):
        log = store.read_logs(*self.key)
        initial = store.list_sessions()[0]
        self.assertEqual((initial["history_open"], initial["status"]),(1,"done"))
        args = self.data()
        issues.mark(*self.key, args)
        current = store.list_sessions()[0]
        self.assertEqual((current["history_open"], current["resolved_nodes"]),(0,1))
        for field in ("done_nodes", "failed_nodes", "total_nodes", "updated_at", "current_canvas_id"):
            self.assertEqual(current[field], initial[field])
        after = store.get_node(*self.key)
        self.assertTrue(after.pop("resolution")["resolved"])
        self.assertEqual(dict(after, resolution=None), self.original)
        self.assertEqual(log, store.read_logs(*self.key))
        self.assertNotIn("排查失败",digest.build(store.get_session_detail(self.sid)))
        issues.mark(*self.key, self.data("reopen"))
        self.assertEqual(store.list_sessions()[0]["history_open"], 1)
        with self.assertRaises(ValueError):
            issues.mark(*self.key, args)

    def test_failed_parent_is_still_blocking_and_rerun_drops_annotation(self):
        issues.mark(*self.key, self.data())
        child = runner.run_node(self.sid, "old", "shell", "下游", "touch unexpected",
                                node_id="child", cwd=self.cwd, parent_ids=["fail"])
        self.assertEqual(child["status"],"blocked")
        self.assertFalse((Path(self.cwd)/"unexpected").exists())
        before = self.data("reopen")
        latest = runner.rerun_node(*self.key, blocking=True)
        self.assertEqual(latest["status"],"failed")
        self.assertFalse(issues.resolved(latest))
        self.assertTrue(issues.resolved(history.list_runs(*self.key)[1]))
        with self.assertRaises(ValueError):
            issues.mark(*self.key, before)

    def test_imported_blocked_and_invalid_updates(self):
        store.create_node(self.sid,"old",node_id="legacy",status="blocked")
        key = (self.sid,"old","legacy")
        item = next(i for i in issues.listing(self.sid)["items"] if i["node_id"]=="legacy")
        args = dict(action="resolve",revision=item["revision"])
        for fields in (dict(note=42),dict(action="approve"),dict(note="x"*501),dict(revision="old")):
            with self.assertRaises(ValueError):
                issues.mark(*key, dict(args,**fields))
        issues.mark(*key,args)
        self.assertTrue(issues.resolved(store.get_node(*key)))
        before = self.data()
        store.update_node(*self.key,status="running")
        with self.assertRaises(ValueError):
            issues.mark(*self.key,before)

    def test_http_restrict_write(self):
        httpd = server.create_server("127.0.0.1",0)
        self.addCleanup(httpd.server_close)
        threading.Thread(target=httpd.serve_forever,daemon=True).start()
        self.addCleanup(httpd.shutdown)
        origin = f"http://127.0.0.1:{httpd.server_port}"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(origin+f"/api/sessions/{self.sid}/issues",timeout=4) as resp:
            raw = resp.read().decode()
            self.assertNotIn("echo original",raw)
            revision = json.loads(raw)["items"][0]["revision"]
        req = urllib.request.Request(origin+"/api/nodes/"+"/".join(self.key)+"/resolution",
                                     json.dumps(dict(action="resolve",revision=revision)).encode(),
                                     {"Content-Type":"application/json","Origin":origin})
        with self.assertRaises(urllib.error.HTTPError) as err:
            opener.open(req,timeout=4)
        self.assertEqual(err.exception.code,403)
        err.exception.close()
        req.add_header("X-CLI-Mesh-Review","1")
        with opener.open(req,timeout=4) as resp:
            self.assertTrue(json.load(resp)["resolved"])

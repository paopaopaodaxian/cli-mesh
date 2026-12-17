from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import control, history, mcp_server, runner, store
from core.deepseek import Stream


def _ok(message: str) -> str:
    return f"print({message!r})"


def _fail(message: str, code: int = 1) -> str:
    return f"import sys; print({message!r}); sys.exit({code})"


def _write(name: str) -> str:
    return f"from pathlib import Path; Path({name!r}).write_text('ok'); print({name!r})"


class DeepseekRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "mesh_home"
        self.workdir = Path(tmp.name) / "work"
        self.home.mkdir(parents=True)
        self.workdir.mkdir(parents=True)
        env = patch.dict(os.environ, CLI_MESH_HOME=str(self.home),
                         CLI_MESH_ADAPTERS=str(self.home / "adapters.json"))
        env.start()
        self.addCleanup(env.stop)
        self.sid, self.cid = "sess_route", "cvs_route"
        store.create_or_get_session(session_id=self.sid, title="Route tests", initiator="shell")
        store.create_canvas(self.sid, "Route tests", canvas_id=self.cid)

    def _use(self, deepseek_script: str, kimi_script: str) -> None:
        def spec(script: str) -> dict:
            cmd = [sys.executable, "-c", script, "{prompt}"]
            return {"cmd": cmd}

        Path(os.environ["CLI_MESH_ADAPTERS"]).write_text(json.dumps(
            {"deepseek": spec(deepseek_script), "kimi": spec(kimi_script)}
        ))

    def _run(self, node_id: str, cli: str = "auto", **kwargs):
        return runner.run_node(
            session_id=self.sid, canvas_id=self.cid, cli=cli,
            label=node_id, prompt="请处理这个任务",
            cwd=str(self.workdir), node_id=node_id, **kwargs,
        )

    def _runs(self, node_id: str):
        return history.list_runs(self.sid, self.cid, node_id)

    def test_auto_success_uses_deepseek_without_fallback(self) -> None:
        self._use(_ok("deepseek-ok"), _write("kimi.ran"))
        self.assertEqual(self._run("auto_ok")["status"], "done")
        runs = self._runs("auto_ok")
        self.assertEqual([r["attempt"] for r in runs], [1])
        self.assertEqual([r["cli"] for r in runs], ["deepseek"])
        self.assertFalse((self.workdir / "kimi.ran").exists())

    def test_auto_failure_falls_back_to_kimi_once(self) -> None:
        self._use(_fail("deepseek-fail", 3), _ok("kimi-ok"))
        self.assertEqual(self._run("auto_fallback")["status"], "done")
        runs = self._runs("auto_fallback")
        self.assertEqual([r["attempt"] for r in runs], [2, 1])
        self.assertEqual([r["cli"] for r in runs], ["kimi", "deepseek"])
        self.assertEqual(runs[0]["fallback_from"], "deepseek")

    def test_missing_dsh_only_auto_can_transfer(self):
        self._use(_ok("unused"), _ok("fallback"))
        path = Path(os.environ["CLI_MESH_ADAPTERS"])
        config = json.loads(path.read_text())
        config["deepseek"]["cmd"] = [str(self.workdir / "missing" / "dsh"),
                                     "headless", "--json", "--", "{prompt}"]
        path.write_text(json.dumps(config))
        node = self._run("missing")
        self.assertEqual((node["status"], node["cli"]), ("done", "kimi"))
        self.assertEqual([(r["cli"], r["exit_code"]) for r in self._runs("missing")],
                         [("kimi", 0), ("deepseek", 127)])
        fixed = self._run("fixed", cli="deepseek")
        self.assertEqual((fixed["status"], fixed["attempt"]), ("failed", 1))
        self.assertEqual(len(self._runs("fixed")), 1)
        pinned = self._run("pinned", cli="kimi")
        self.assertEqual((pinned["status"], pinned["attempt"]), ("done", 1))

    def test_codex_and_agy_mcp_defaults_and_explicit_kimi(self):
        self._use(_fail("first"), _ok("fallback"))
        for owner in ("codex", "agy"):
            with self.subTest(owner=owner):
                sid = owner + "_demo"
                store.create_or_get_session(sid, "Demo", owner)
                args = dict(session_id=sid, label="sample", prompt="demo",
                            cwd=str(self.workdir), view="full")
                node = mcp_server._handle_tool_call("dispatch_cli", args)["node"]
                self.assertEqual((node["canvas_id"], node["requested_cli"], node["cli"],
                                  node["fallback_from"], node["status"]),
                                 ("main", "auto", "kimi", "deepseek", "done"))
                args["cli"] = "kimi"
                fixed = mcp_server._handle_tool_call("dispatch_cli", args)["node"]
                self.assertEqual((fixed["requested_cli"], fixed["attempt"], fixed["fallback_from"]),
                                 ("kimi", 1, None))

    def test_verify_and_artifact_failures_fall_back(self) -> None:
        for case, kwargs in (
            ("verify", {"verify_cmd": "test -f verify.txt"}),
            ("artifact", {"artifacts": ["artifact.txt"]}),
        ):
            with self.subTest(case=case):
                self._use(_ok("deepseek-ok"), _write(f"{case}.txt"))
                self.assertEqual(self._run(f"auto_{case}", **kwargs)["status"], "done")
                runs = self._runs(f"auto_{case}")
                self.assertEqual([r["cli"] for r in runs], ["kimi", "deepseek"])

    def test_both_failing_does_not_loop(self) -> None:
        self._use(_fail("deepseek-fail", 3), _fail("kimi-fail", 4))
        self.assertEqual(self._run("auto_both_fail")["status"], "failed")
        runs = self._runs("auto_both_fail")
        self.assertEqual([r["attempt"] for r in runs], [2, 1])
        self.assertEqual([r["cli"] for r in runs], ["kimi", "deepseek"])

    def test_explicit_cli_never_falls_back(self) -> None:
        self._use(_fail("deepseek-fail"), _ok("kimi-ok"))
        self.assertEqual(self._run("explicit_deepseek", cli="deepseek")["status"], "failed")
        self.assertEqual([r["cli"] for r in self._runs("explicit_deepseek")], ["deepseek"])
        self._use(_ok("deepseek-ok"), _fail("kimi-fail"))
        self.assertEqual(self._run("explicit_kimi", cli="kimi")["status"], "failed")
        self.assertEqual([r["cli"] for r in self._runs("explicit_kimi")], ["kimi"])

    def test_rerun_auto_prefers_deepseek_again(self) -> None:
        counted = (
            "from pathlib import Path; import sys; p=Path('.ds_count'); "
            "n=int(p.read_text())+1 if p.exists() else 1; "
            "p.write_text(str(n)); print(f'deepseek-{n}'); sys.exit(1 if n == 1 else 0)"
        )
        self._use(counted, _write("kimi.ran"))
        self.assertEqual(self._run("auto_rerun")["status"], "done")
        rerun = runner.rerun_node(self.sid, self.cid, "auto_rerun", blocking=True)
        self.assertEqual(rerun["status"], "done")
        runs = self._runs("auto_rerun")
        self.assertEqual([r["attempt"] for r in runs], [3, 2, 1])
        self.assertEqual([r["cli"] for r in runs], ["deepseek", "kimi", "deepseek"])


    def test_default_mcp_and_review_do_not_send_to_kimi(self):
        self._use(_ok("done"), _write("kimi.ran"))
        args = dict(session_id=self.sid, canvas_id=self.cid, label="draft", prompt="demo",
                    cwd=str(self.workdir), require_review=True)
        node = mcp_server._handle_tool_call("dispatch_cli", args)["node"]
        self.assertEqual((node["cli"], node["status"]), ("deepseek", "review"))
        self.assertFalse((self.workdir / "kimi.ran").exists())

    def test_timeout_hands_over_and_retries_are_bounded(self):
        self._use("import time; time.sleep(5)", _ok("fallback"))
        node = self._run("timed", timeout=1, idle_timeout=0, max_retries=2)
        self.assertEqual((node["cli"], node["status"], node["attempt"]), ("kimi", "done", 2))
        self.assertTrue(self._runs("timed")[1]["timed_out"])
        self._use(_fail("ds"), _fail("kimi"))
        node = self._run("retry", max_retries=1)
        self.assertEqual([r["cli"] for r in self._runs("retry")], ["kimi","deepseek","deepseek"])
        self.assertEqual(node["status"], "failed")
        self.assertEqual(self._run("dependent", parent_ids=["retry"])["status"], "blocked")

    def test_shared_partial_work_and_handoff_receipt(self):
        self._use(_write("one"), _write("two"))
        node = self._run("partial", artifacts=["one", "two"], verify_cmd="test -s one && test -s two")
        self.assertEqual(node["verification"], "passed")
        receipt = control.receipt(node, "compact")
        self.assertEqual(receipt["fallback_from"], "deepseek")
        self.assertIn("two", receipt["fallback_reason"])

    def test_dsh_unfinished_marker_and_no_internal_payload_in_log(self):
        fake = self.workdir/"dsh"
        events = [{"type":"thinking","text":"PRIVATE"},
                  {"type":"tool_call","tool":"read","input":"PRIVATE"},
                  {"type":"tool_result","result":"PRIVATE"},
                  {"type":"final","reason":{"kind":"completed"},"text":"CLI_MESH_UNFINISHED missing data"}]
        fake.write_text("#!" + sys.executable + "\n" + _ok("\n".join(map(json.dumps,events))))
        fake.chmod(0o700)
        self._use(_ok("ignored"), _ok("done"))
        path = Path(os.environ["CLI_MESH_ADAPTERS"])
        config = json.loads(path.read_text())
        config["deepseek"]["cmd"] = [str(fake), "headless", "--json", "--", "{prompt}"]
        path.write_text(json.dumps(config))
        node = self._run("incomplete")
        self.assertEqual((node["cli"],node["status"]), ("kimi","done"))
        self.assertIn("missing data",node["fallback_reason"])
        logs = history.read_logs(self.sid,self.cid,"incomplete",self._runs("incomplete")[1]["run_id"])
        self.assertNotIn("PRIVATE",logs["log"])
        self.assertIn("read",logs["log"])


class DeepSeekStreamTests(unittest.TestCase):
    SID = "session-12345678-1234-4234-8234-123456789abc"
    SID2 = "session-87654321-4321-4321-8321-cba987654321"
    CWD = "/work/project"

    @staticmethod
    def _step(total, inp, out, cache=10):
        return json.dumps({"type": "status", "phase": "step_end", "usage": {
            "inputTokens": inp, "outputTokens": out,
            "cacheReadTokens": cache, "totalTokens": total,
        }})

    @staticmethod
    def _final(sid=None, text="ok"):
        event = {"type": "final", "reason": {"kind": "completed"}, "text": text}
        if sid is not None:
            event["sessionId"] = sid
        return json.dumps(event)

    def test_meter_does_not_double_count_cache(self):
        stream = Stream()
        usage = dict(inputTokens=9, cacheReadTokens=10, outputTokens=2, totalTokens=21)
        for _ in range(2):
            stream.feed(json.dumps(dict(type="status",phase="step_end",usage=usage)))
        stream.feed(json.dumps(dict(type="final",reason=dict(kind="completed"),text="ok")))
        stream.finish()
        self.assertEqual(stream.usage,dict(model="deepseek",source="actual",input_tokens=38,
                                          output_tokens=4,total_tokens=42,cached_tokens=20))

    def test_incomplete_step_or_missing_answer(self):
        stream = Stream()
        stream.feed('{"type":"status","phase":"step_end"}')
        stream.feed('{"type":"final","reason":{"kind":"completed"},"text":" "}')
        stream.finish()
        self.assertTrue(stream.error)
        self.assertIsNone(stream.usage)
        self.assertTrue(Stream().finish())

    def test_session_metadata_and_latest_context_keep_cumulative_usage(self):
        stream = Stream()
        session = json.dumps({"type": "session", "sessionId": self.SID,
                              "cwd": self.CWD, "payload": "PRIVATE"})
        self.assertIsNone(stream.feed(session))
        stream.feed(self._step(21, 9, 2))
        stream.feed(self._step(30, 8, 12))
        self.assertEqual(stream.feed(self._final(self.SID)), "ok")
        self.assertIsNone(stream.finish())
        self.assertEqual((stream.sid, stream.cwd, stream.context), (self.SID, self.CWD, 30))
        self.assertEqual(stream.usage, dict(
            model="deepseek", source="actual", input_tokens=37,
            output_tokens=14, cached_tokens=20, total_tokens=51,
        ))
        self.assertNotIn("PRIVATE", stream.text + stream.error)

    def test_missing_session_id_keeps_success_usage_and_context(self):
        stream = Stream()
        stream.feed(self._step(21, 9, 2))
        stream.feed(self._final())
        self.assertIsNone(stream.finish())
        self.assertEqual((stream.sid, stream.cwd), ("", ""))
        self.assertEqual(stream.context, 21)
        self.assertEqual(stream.usage["total_tokens"], 21)

    def test_conflicting_or_malformed_session_id_is_cleared_on_finish(self):
        cases = (
            ("bad-format", {"type": "session", "sessionId": "not-a-session-id", "cwd": self.CWD},
             self._final(self.SID)),
            ("missing-prefix", {"type": "session",
                                "sessionId": "12345678-1234-4234-8234-123456789abc",
                                "cwd": self.CWD}, self._final(self.SID)),
            ("missing-cwd", {"type": "session", "sessionId": self.SID},
             self._final(self.SID)),
            ("missing-final-id", {"type": "session", "sessionId": self.SID, "cwd": self.CWD},
             self._final()),
            ("final-conflict", {"type": "session", "sessionId": self.SID, "cwd": self.CWD},
             self._final(self.SID2)),
            ("no-session-event", None, self._final(self.SID)),
        )
        for name, session, final in cases:
            with self.subTest(name=name):
                stream = Stream()
                if session is not None:
                    stream.feed(json.dumps(session))
                stream.feed(self._step(21, 9, 2))
                stream.feed(final)
                self.assertIsNone(stream.finish())
                self.assertEqual(stream.sid, "")
                self.assertEqual(stream.text, "ok")
                self.assertEqual(stream.context, 21)
                self.assertEqual(stream.usage["total_tokens"], 21)

    def test_duplicate_conflicting_session_event_clears_sid(self):
        stream = Stream()
        stream.feed(json.dumps({"type": "session", "sessionId": self.SID, "cwd": self.CWD}))
        stream.feed(json.dumps({"type": "session", "sessionId": self.SID, "cwd": "/other"}))
        stream.feed(self._final(self.SID))
        self.assertIsNone(stream.finish())
        self.assertEqual(stream.sid, "")

    def test_unreliable_usage_zeroes_context(self):
        stream = Stream()
        stream.feed(json.dumps({"type": "session", "sessionId": self.SID, "cwd": self.CWD}))
        stream.feed(self._step(21, 9, 2))
        stream.feed(json.dumps({"type": "status", "phase": "step_end",
                                "usage": {"inputTokens": 1, "outputTokens": 1,
                                          "totalTokens": 99}}))
        stream.feed(self._final(self.SID))
        self.assertIsNone(stream.finish())
        self.assertEqual(stream.context, 0)
        self.assertIsNone(stream.usage)


if __name__ == "__main__":
    unittest.main()

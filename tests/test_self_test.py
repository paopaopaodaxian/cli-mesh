from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import history, runner, store

_UNSET = object()


def _report(*, self_test=_UNSET, summary="ok", open_risks=(), verification=None, code=0):
    data = {"summary": summary, "open_risks": list(open_risks)}
    if self_test is not _UNSET:
        data["self_test"] = self_test
    if verification is not None:
        data["verification"] = verification
    payload = json.dumps(data, ensure_ascii=False)
    return (
        "import os, sys; from pathlib import Path; "
        f"Path(os.environ['CLI_MESH_RESULT']).write_text({payload!r}, encoding='utf-8'); "
        f"sys.exit({int(code)})"
    )


class SelfTestHandoffTests(unittest.TestCase):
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
        self.sid, self.cid = "sess_self_test", "cvs_self_test"
        store.create_or_get_session(session_id=self.sid, title="Self test", initiator="shell")
        store.create_canvas(self.sid, "Self test", canvas_id=self.cid)

    def _use(self, deepseek_script: str, kimi_script: str | None = None) -> None:
        kimi = kimi_script or _report(self_test={"status": "passed", "detail": "unused"})

        def spec(script: str) -> dict:
            return {"cmd": [sys.executable, "-c", script, "{prompt}"]}

        Path(os.environ["CLI_MESH_ADAPTERS"]).write_text(
            json.dumps({"deepseek": spec(deepseek_script), "kimi": spec(kimi)}),
            encoding="utf-8",
        )

    def _run(self, node_id: str, cli: str = "deepseek", prompt: str = "请处理这个任务", **kwargs):
        return runner.run_node(
            session_id=self.sid, canvas_id=self.cid, cli=cli,
            label=node_id, prompt=prompt, cwd=str(self.workdir), node_id=node_id, **kwargs,
        )

    def test_passed_report_exposes_status_and_detail(self) -> None:
        self._use(_report(self_test={"status": "passed", "detail": "自检通过"}))
        node = self._run("passed")
        self.assertEqual(node["status"], "done")
        self.assertEqual(node["handoff"]["self_test"]["status"], "passed")
        self.assertEqual(node["handoff"]["self_test"]["detail"], "自检通过")

    def test_missing_and_invalid_are_normalized(self) -> None:
        self._use(_report())
        node = self._run("missing")
        self.assertEqual((node["status"], node["handoff"]["self_test"]["status"]), ("done", "missing"))
        self.assertIsInstance(node["handoff"]["self_test"]["detail"], str)

        bad_values = (
            {"status": "unknown", "detail": "非法状态"},
            {"status": "passed", "detail": 123},
            "not-an-object",
        )
        for index, value in enumerate(bad_values):
            with self.subTest(value=value):
                self._use(_report(self_test=value))
                node = self._run(f"invalid_{index}")
                self.assertEqual(node["handoff"]["self_test"]["status"], "invalid")
                self.assertTrue(node["handoff"]["self_test"]["detail"])

    def test_failed_self_test_fails_even_with_zero_exit(self) -> None:
        for cli in ("deepseek", "kimi"):
            with self.subTest(cli=cli):
                failed = _report(self_test={"status": "failed", "detail": "自检失败"})
                self._use(failed, failed)
                node = self._run(f"failed_{cli}", cli=cli)
                self.assertEqual((node["status"], node["exit_code"]), ("failed", 0))
                self.assertEqual(node["handoff"]["self_test"]["status"], "failed")
                self.assertEqual(node["handoff"]["self_test"]["detail"], "自检失败")

    def test_auto_hands_over_to_kimi_with_independent_result(self) -> None:
        self._use(
            _report(self_test={"status": "failed", "detail": "deepseek 自检失败"}),
            _report(self_test={"status": "passed", "detail": "kimi 自检通过"}),
        )
        node = self._run("auto_self_test", cli="auto")
        self.assertEqual((node["status"], node["cli"], node["fallback_from"]),
                         ("done", "kimi", "deepseek"))
        self.assertEqual((node["handoff"]["self_test"]["status"],
                          node["handoff"]["self_test"]["detail"]),
                         ("passed", "kimi 自检通过"))
        runs = history.list_runs(self.sid, self.cid, "auto_self_test")
        self.assertEqual([run["cli"] for run in runs], ["kimi", "deepseek"])
        self.assertEqual(runs[1]["handoff"]["self_test"]["status"], "failed")
        self.assertEqual(runs[1]["handoff"]["self_test"]["detail"], "deepseek 自检失败")

    def test_skipped_is_recorded_without_failing(self) -> None:
        self._use(_report(self_test={"status": "skipped", "detail": "环境不支持"}))
        node = self._run("skipped")
        self.assertEqual(node["status"], "done")
        self.assertEqual((node["handoff"]["self_test"]["status"],
                          node["handoff"]["self_test"]["detail"]),
                         ("skipped", "环境不支持"))

    def test_verify_failure_beats_self_reported_success_and_report_cannot_override(self) -> None:
        self._use(_report(self_test={"status": "passed", "detail": "自称通过"},
                          verification="passed"))
        node = self._run("verify_fail", verify_cmd="test -f missing.txt")
        self.assertEqual((node["status"], node["verification"]), ("failed", "failed"))
        self.assertEqual(node["handoff"]["verification"], "failed")
        self.assertEqual(node["handoff"]["self_test"]["status"], "passed")

        self._use(_report(self_test={"status": "passed", "detail": "通过"},
                          verification="failed"))
        node = self._run("verify_pass", verify_cmd="true")
        self.assertEqual((node["status"], node["verification"]), ("done", "passed"))
        self.assertEqual(node["handoff"]["verification"], "passed")

    def test_shell_does_not_require_self_test(self) -> None:
        node = self._run("shell_ok", cli="shell", prompt=":")
        self.assertEqual(node["status"], "done")
        self.assertNotIn("self_test", node["handoff"])

    def test_verifier_cannot_rewrite_executor_evidence(self):
        self._use(_report(self_test={"status":"skipped","detail":"no fixture"}))
        node = self._run("freeze", verify_cmd='echo null > "$CLI_MESH_RESULT"')
        self.assertEqual(node["verification"], "passed")
        self.assertEqual(node["handoff"]["self_test"], {"status":"skipped","detail":"no fixture"})


if __name__ == "__main__":
    unittest.main()

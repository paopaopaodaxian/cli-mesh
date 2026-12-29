from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import history, mcp_server, recovery, runner, scheduler, store


TERMINAL_STATUSES = {"done", "failed", "blocked"}
POLL_INTERVAL_SEC = 0.02
WAIT_TIMEOUT_SEC = 15.0


class SchedulerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name) / "mesh_home"
        self.workdir = Path(self._tmp.name) / "work"
        self.home.mkdir(parents=True)
        self.workdir.mkdir(parents=True)
        self._old_home = os.environ.get("CLI_MESH_HOME")
        self._old_cwd = os.getcwd()
        os.environ["CLI_MESH_HOME"] = str(self.home)
        os.chdir(self.workdir)

        self.sid = "sess_scheduler"
        self.cid = "cvs_scheduler"
        store.create_or_get_session(
            session_id=self.sid,
            title="Scheduler tests",
            initiator="shell",
        )
        store.create_canvas(
            self.sid,
            "Scheduler tests",
            canvas_id=self.cid,
        )
        self._async_node_ids = []
        self._release_files = []

    def tearDown(self) -> None:
        try:
            for path in self._release_files:
                try:
                    path.touch()
                except OSError:
                    pass
            deadline = time.monotonic() + 5.0
            for node_id in self._async_node_ids:
                while time.monotonic() < deadline:
                    try:
                        node = store.get_node(self.sid, self.cid, node_id)
                    except Exception:
                        break
                    if node.get("status") in TERMINAL_STATUSES:
                        break
                    time.sleep(POLL_INTERVAL_SEC)
        finally:
            os.chdir(self._old_cwd)
            if self._old_home is None:
                os.environ.pop("CLI_MESH_HOME", None)
            else:
                os.environ["CLI_MESH_HOME"] = self._old_home
            self._tmp.cleanup()

    def _run(self, node_id: str, prompt: str, **kwargs):
        node = runner.run_node(
            session_id=self.sid,
            canvas_id=self.cid,
            cli="shell",
            label=node_id,
            prompt=prompt,
            cwd=str(self.workdir),
            node_id=node_id,
            **kwargs,
        )
        if kwargs.get("background"):
            self._async_node_ids.append(node["node_id"])
        return node

    def _wait_terminal(self, node_id: str):
        deadline = time.monotonic() + WAIT_TIMEOUT_SEC
        while True:
            node = store.get_node(self.sid, self.cid, node_id)
            if node.get("status") in TERMINAL_STATUSES:
                return node
            if time.monotonic() >= deadline:
                self.fail(
                    f"Node {node_id!r} did not finish; "
                    f"last status={node.get('status')!r}"
                )
            time.sleep(POLL_INTERVAL_SEC)

    def _wait_for_files(self, *paths: Path) -> None:
        deadline = time.monotonic() + WAIT_TIMEOUT_SEC
        while True:
            missing = [str(path.name) for path in paths if not path.exists()]
            if not missing:
                return
            if time.monotonic() >= deadline:
                self.fail(f"File barrier was not reached; missing={missing}")
            time.sleep(POLL_INTERVAL_SEC)

    def _history(self, node_id: str, expected_attempts):
        runs = history.list_runs(self.sid, self.cid, node_id)
        self.assertEqual(
            [run["attempt"] for run in runs],
            expected_attempts,
        )
        return runs

    def _run_log(self, node_id: str, run_id: str) -> str:
        return history.read_logs(self.sid, self.cid, node_id, run_id)["log"]

    def test_recover_only_unstarted_dependency_chain(self):
        self._run("ready", "echo once >> ready")
        root = self._run("gate", "test -f allow", idle_timeout=360)
        self._run("other", "exit 1")
        self._run("left", "echo L > left", parent_ids=["gate", "ready"])
        self._run("right", "echo R > right", parent_ids=["gate"])
        self._run("merge", "cat left right > merged", parent_ids=["left", "right"])
        self._run("unrelated", "exit 9", parent_ids=["other", "gate"])
        self._run("resolved", "exit 8", parent_ids=["gate"])
        store.update_node(self.sid, self.cid, "resolved", resolution={"resolved": True})
        req = dict(session_id=self.sid, canvas_id=self.cid, node_id="gate",
                   action="preview", run_id=root["run_id"], idle_timeout=480)
        preview = mcp_server._handle_tool_call("recover_tasks", req)
        ids = [row["node_id"] for row in preview["nodes"]]
        self.assertEqual(ids, ["gate", "left", "right", "merge"])
        self.assertEqual(store.get_node(self.sid, self.cid, "gate")["attempt"], 1)
        req.update(action="confirm", fingerprint=preview["fingerprint"])
        with self.assertRaises(ValueError):
            mcp_server._handle_tool_call("recover_tasks", dict(req, idle_timeout=1))
        (self.workdir / "allow").touch()
        self._async_node_ids.extend(ids)
        submitted = mcp_server._handle_tool_call("recover_tasks", req)
        self.assertEqual(submitted["node_ids"], ids)
        with self.assertRaises(ValueError):
            mcp_server._handle_tool_call("recover_tasks", req)
        self.assertEqual(self._wait_terminal("merge")["status"], "done")
        self.assertEqual((self.workdir / "merged").read_text(), "L\nR\n")
        self.assertEqual((self.workdir / "ready").read_text(), "once\n")
        self.assertEqual(store.get_node(self.sid, self.cid, "gate")["idle_timeout"], 480)
        for nid in ids:
            self._history(nid, [2, 1])
        for nid in ["unrelated", "other", "resolved"]:
            self.assertEqual(store.get_node(self.sid, self.cid, nid)["attempt"], 1)

    def test_recovery_refuses_replaced_outputs(self):
        root = self._run("gate", "exit 1")
        self._run("child", "echo retry > output", parent_ids=["gate"], artifacts=["output"])
        self._run("replacement", "echo fixed > output", artifacts=["./output"])
        with self.assertRaisesRegex(ValueError, "replacement"):
            recovery.process(self.sid, self.cid, "gate", dict(action="preview", run_id=root["run_id"]))
        self.assertEqual((self.workdir / "output").read_text(), "fixed\n")

    def test_recovery_rejects_changed_plan_before_launch(self):
        root = self._run("gate", "echo ok", verify_cmd="exit 1")
        self._run("child", "echo unsafe", parent_ids=["gate"])
        req = dict(action="preview", run_id=root["run_id"])
        plan = recovery.process(self.sid, self.cid, "gate", req)
        store.update_node(self.sid, self.cid, "child", resolution={"resolved": True})
        with self.assertRaises(ValueError):
            recovery.process(self.sid, self.cid, "gate",
                             dict(req, action="confirm", fingerprint=plan["fingerprint"]))
        self.assertEqual(store.get_node(self.sid, self.cid, "gate")["attempt"], 1)

    def test_two_parents_run_in_parallel_and_child_waits_for_both(self) -> None:
        release = self.workdir / "release"
        self._release_files.append(release)
        parents = {}
        for name in ("a", "b"):
            parents[name] = self._run(
                f"parent_{name}",
                f": > parent-{name}.started; "
                "while [ ! -f release ]; do sleep 0.02; done; "
                f": > parent-{name}.finished",
                background=True,
                idle_timeout=0,
                timeout=30,
            )
            self.assertIn(parents[name]["status"], {"queued", "running"})

        child = self._run(
            "child_after_both",
            "[ -f parent-a.finished ] && [ -f parent-b.finished ] && "
            "echo child-ran > child.ran",
            parent_ids=[parents["a"]["node_id"], parents["b"]["node_id"]],
            background=True,
        )
        self.assertEqual(child["status"], "queued")

        try:
            self._wait_for_files(
                self.workdir / "parent-a.started",
                self.workdir / "parent-b.started",
            )
            self.assertEqual(
                store.get_node(self.sid, self.cid, child["node_id"])["status"],
                "queued",
            )
            self.assertFalse((self.workdir / "child.ran").exists())
        finally:
            release.touch()

        for parent in parents.values():
            self.assertEqual(
                self._wait_terminal(parent["node_id"])["status"],
                "done",
            )
        self.assertEqual(self._wait_terminal(child["node_id"])["status"], "done")
        self.assertEqual((self.workdir / "child.ran").read_text().strip(), "child-ran")

    def test_failed_parent_blocks_downstream(self) -> None:
        parent = self._run("failed_parent", "echo parent-failed; exit 9")
        self.assertEqual(parent["status"], "failed")

        child = self._run(
            "blocked_child",
            "echo should-not-run > downstream.ran",
            parent_ids=[parent["node_id"]],
        )
        self.assertEqual(child["status"], "blocked")
        self.assertFalse((self.workdir / "downstream.ran").exists())

    def test_parent_ids_must_exist_in_same_canvas(self) -> None:
        other_cid = "cvs_other"
        store.create_canvas(self.sid, "Other canvas", canvas_id=other_cid)
        store.create_node(
            session_id=self.sid,
            canvas_id=other_cid,
            cli="shell",
            label="cross-canvas-parent",
            cwd=str(self.workdir),
            status="done",
            node_id="cross_canvas_parent",
        )

        for case, parent_id in (
            ("missing", "does_not_exist"),
            ("cross_canvas", "cross_canvas_parent"),
        ):
            with self.subTest(case=case):
                with self.assertRaises((ValueError, FileNotFoundError)):
                    self._run(
                        f"invalid_{case}",
                        f"echo should-not-run > invalid-{case}.ran",
                        parent_ids=[parent_id],
                    )
                self.assertFalse((self.workdir / f"invalid-{case}.ran").exists())

    def test_retry_succeeds_and_preserves_attempt_logs(self) -> None:
        node = self._run(
            "retry_success",
            "count=0; if [ -f retry-success.count ]; then "
            "count=$(cat retry-success.count); fi; "
            "count=$((count + 1)); echo \"$count\" > retry-success.count; "
            "echo \"retry-success-attempt-$count\"; "
            "if [ \"$count\" -eq 1 ]; then exit 1; fi",
            max_retries=2,
        )
        self.assertEqual(node["status"], "done")
        self.assertEqual(node["exit_code"], 0)
        self.assertEqual(
            (self.workdir / "retry-success.count").read_text().strip(),
            "2",
        )

        runs = self._history("retry_success", [2, 1])
        for run in runs:
            self.assertIn(
                f"retry-success-attempt-{run['attempt']}",
                self._run_log("retry_success", run["run_id"]),
            )

    def test_retry_exhaustion_records_all_attempts(self) -> None:
        node = self._run(
            "retry_exhausted",
            "count=0; if [ -f retry-exhausted.count ]; then "
            "count=$(cat retry-exhausted.count); fi; "
            "count=$((count + 1)); echo \"$count\" > retry-exhausted.count; "
            "echo \"retry-exhausted-attempt-$count\"; exit 7",
            max_retries=2,
        )
        self.assertEqual(node["status"], "failed")
        self.assertEqual(node["exit_code"], 7)
        self.assertEqual(
            (self.workdir / "retry-exhausted.count").read_text().strip(),
            "3",
        )

        runs = self._history("retry_exhausted", [3, 2, 1])
        for run in runs:
            self.assertIn(
                f"retry-exhausted-attempt-{run['attempt']}",
                self._run_log("retry_exhausted", run["run_id"]),
            )

    def test_verify_cmd_failure_and_success(self) -> None:
        failed = self._run(
            "verify_failed",
            "echo main-command-ran > verify-failed.txt",
            verify_cmd="test -f required-by-verifier.txt",
        )
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["verification"], "failed")
        self.assertEqual(failed["exit_code"], 0)
        self.assertTrue((self.workdir / "verify-failed.txt").exists())

        passed = self._run(
            "verify_passed",
            "echo accepted > accepted.txt",
            verify_cmd="test -f accepted.txt",
        )
        self.assertEqual(passed["status"], "done")
        self.assertEqual(passed["verification"], "passed")
        self.assertEqual(passed["exit_code"], 0)

    def test_unchanged_artifact_fails_node(self) -> None:
        artifact = self.workdir / "unchanged.txt"
        artifact.write_text("original", encoding="utf-8")
        old_timestamp = time.time() - 3600
        os.utime(artifact, (old_timestamp, old_timestamp))

        node = self._run(
            "unchanged_artifact",
            "echo command-succeeded-without-writing",
            artifacts=["unchanged.txt"],
        )
        self.assertEqual(node["status"], "failed")
        self.assertEqual(node["exit_code"], 0)
        self.assertEqual(node["artifact_check"]["unchanged"], ["unchanged.txt"])
        self.assertEqual(node["artifact_check"]["missing"], [])
        self.assertEqual(artifact.read_text(encoding="utf-8"), "original")

    def test_rerun_preserves_previous_run_history(self) -> None:
        original = self._run(
            "rerun_history",
            "count=0; if [ -f rerun.count ]; then count=$(cat rerun.count); fi; "
            "count=$((count + 1)); echo \"$count\" > rerun.count; "
            "echo \"rerun-attempt-$count\"",
        )
        self.assertEqual(original["status"], "done")
        first_runs = self._history("rerun_history", [1])
        first_run_id = first_runs[0]["run_id"]
        self.assertIn("rerun-attempt-1", self._run_log("rerun_history", first_run_id))

        rerun = runner.rerun_node(
            self.sid,
            self.cid,
            "rerun_history",
            blocking=True,
        )
        self.assertEqual(rerun["status"], "done")
        runs = self._history("rerun_history", [2, 1])
        self.assertEqual(runs[1]["run_id"], first_run_id)
        self.assertNotEqual(runs[0]["run_id"], first_run_id)

        old_log = self._run_log("rerun_history", first_run_id)
        current_log = self._run_log("rerun_history", runs[0]["run_id"])
        self.assertIn("rerun-attempt-1", old_log)
        self.assertNotIn("rerun-attempt-2", old_log)
        self.assertIn("rerun-attempt-2", current_log)


class ConcurrencyLimitTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name) / "home"
        self.home.mkdir()
        patcher = patch.dict(os.environ, {"CLI_MESH_HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("CLI_MESH_MAX_CONCURRENT", None)

    def _write_limit(self, content: str) -> Path:
        path = self.home / "max_concurrent"
        path.write_text(content, encoding="utf-8")
        return path

    def test_defaults_to_three_without_file(self) -> None:
        self.assertFalse((self.home / "max_concurrent").exists())
        self.assertEqual(scheduler._limit(), 3)

    def test_reads_file_value_and_trailing_newline(self) -> None:
        self._write_limit("8")
        self.assertEqual(scheduler._limit(), 8)
        self._write_limit("8\n")
        self.assertEqual(scheduler._limit(), 8)
        self._write_limit("8\r\n")
        self.assertEqual(scheduler._limit(), 8)

    def test_environment_overrides_file(self) -> None:
        self._write_limit("8")
        with patch.dict(os.environ, {"CLI_MESH_MAX_CONCURRENT": "2"}):
            self.assertEqual(scheduler._limit(), 2)
        with patch.dict(os.environ, {"CLI_MESH_MAX_CONCURRENT": "1"}):
            self.assertEqual(scheduler._limit(), 1)
        with patch.dict(os.environ, {"CLI_MESH_MAX_CONCURRENT": "32"}):
            self.assertEqual(scheduler._limit(), 32)

    def test_invalid_file_values_raise(self) -> None:
        for content in ("", "abc", "8\n9", "3.5", " 8", "8 9", "8\n\n"):
            with self.subTest(content=content):
                path = self._write_limit(content)
                with self.assertRaises(ValueError) as caught:
                    scheduler._limit()
                self.assertIn(str(path), str(caught.exception))

    def test_file_out_of_range_raises(self) -> None:
        for content in ("0", "33", "-1", "33\n"):
            with self.subTest(content=content):
                _ = self._write_limit(content)
                with self.assertRaises(ValueError) as caught:
                    scheduler._limit()
                self.assertIn("1 到 32", str(caught.exception))

    def test_invalid_environment_raises(self) -> None:
        self._write_limit("8")
        for value in ("abc", "", "3.5"):
            with self.subTest(value=value):
                with patch.dict(os.environ, {"CLI_MESH_MAX_CONCURRENT": value}):
                    with self.assertRaises(ValueError) as caught:
                        scheduler._limit()
                    self.assertIn("CLI_MESH_MAX_CONCURRENT", str(caught.exception))

    def test_environment_out_of_range_raises(self) -> None:
        self._write_limit("8")
        for value in ("0", "33", "-1"):
            with self.subTest(value=value):
                with patch.dict(os.environ, {"CLI_MESH_MAX_CONCURRENT": value}):
                    with self.assertRaises(ValueError) as caught:
                        scheduler._limit()
                    self.assertIn("1 到 32", str(caught.exception))


if __name__ == "__main__":
    unittest.main()

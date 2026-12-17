"""Batch dispatch acceptance checks through the MCP tool dispatcher."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from core import batch, mcp_server, scheduler, store


class BatchDispatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name)
        env = patch.dict(os.environ, CLI_MESH_HOME=str(self.cwd / "data"),
                         CLI_MESH_MAX_CONCURRENT="2")
        env.start()
        self.addCleanup(env.stop)
        store.create_or_get_session("s", "Demo", "shell")
        store.create_canvas("s", "DAG", canvas_id="c")
        self.base_args = dict(
            session_id="s", canvas_id="c", cwd=str(self.cwd), cli="shell"
        )

    def call(self, tasks, **overrides):
        args = dict(self.base_args, tasks=tasks)
        args.update(overrides)
        return mcp_server._handle_tool_call("dispatch_batch", args)

    def wait(self, node_ids, timeout=15):
        if isinstance(node_ids, str):
            node_ids = [node_ids]
        deadline = time.monotonic() + timeout
        pending = set(node_ids)
        last = {}
        while time.monotonic() < deadline:
            for node_id in list(pending):
                meta = store.get_node("s", "c", node_id)
                last[node_id] = meta
                if meta["status"] in ("done", "failed", "blocked"):
                    pending.discard(node_id)
            if not pending:
                return last
            time.sleep(0.04)
        self.fail({
            node_id: (last.get(node_id, {}).get("status"),
                      last.get(node_id, {}).get("reason"))
            for node_id in pending
        })

    def canvas_node_ids(self):
        data = mcp_server._handle_tool_call(
            "get_canvas_status", {"session_id": "s", "canvas_id": "c"}
        )
        return [node["node_id"] for node in data["canvas"]["nodes"]]

    def test_dag_out_of_order_parallel_then_join(self):
        wait_peer = (
            'touch {me}.ready; i=0; '
            'while [ ! -f {peer}.ready ] && [ "$i" -lt 80 ]; do '
            'sleep 0.05; i=$((i+1)); done; '
            'test -f {peer}.ready || exit 9; echo {value} > {me}.txt'
        )
        tasks = [
            {
                "node_id": "join",
                "label": "join",
                "prompt": "cat a.txt b.txt > joined.txt",
                "parent_ids": ["a", "b"],
                "artifacts": ["joined.txt"],
                "verify_cmd": "test -s joined.txt",
            },
            {
                "node_id": "b",
                "label": "b",
                "prompt": wait_peer.format(me="b", peer="a", value="B"),
                "artifacts": ["b.txt"],
            },
            {
                "node_id": "a",
                "label": "a",
                "prompt": wait_peer.format(me="a", peer="b", value="A"),
                "artifacts": ["a.txt"],
            },
        ]
        result = self.call(tasks)
        self.assertTrue(result["ok"])
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["session_id"], "s")
        self.assertEqual(result["canvas_id"], "c")
        self.assertEqual(len(result["node_ids"]), 3)
        self.assertEqual(set(result["node_ids"]), {"a", "b", "join"})
        self.assertEqual(set(result["submitted"]), {"a", "b", "join"})
        self.assertEqual(result["reused"], [])

        states = self.wait(["join"])
        self.assertEqual(states["join"]["status"], "done",
                         states["join"].get("reason"))
        self.assertEqual(states["join"].get("verification"), "passed")
        for node_id in ("a", "b"):
            meta = store.get_node("s", "c", node_id)
            self.assertEqual(meta["status"], "done", meta.get("reason"))
        self.assertEqual(
            (self.cwd / "joined.txt").read_text(encoding="utf-8").split(),
            ["A", "B"],
        )
        self.assertEqual(
            set(store.get_node("s", "c", "join")["parent_ids"]), {"a", "b"}
        )

    def test_duplicate_submission_reuses_without_rerun(self):
        task = {
            "node_id": "once",
            "label": "once",
            "prompt": "echo run >> count.txt; echo ok > once.txt",
        }
        first = self.call([dict(task)])
        self.assertTrue(first["ok"])
        self.assertEqual(first["errors"], [])
        self.assertEqual(first["node_ids"], ["once"])
        self.assertEqual(first["submitted"], ["once"])
        self.assertEqual(first["reused"], [])
        states = self.wait(["once"])
        self.assertEqual(states["once"]["status"], "done")
        self.assertEqual(
            (self.cwd / "count.txt").read_text(encoding="utf-8").split(),
            ["run"],
        )
        before = store.get_node("s", "c", "once")

        second = self.call([
            dict(task),
            {
                "node_id": "twice",
                "label": "twice",
                "prompt": "echo twice > twice.txt",
            },
        ])
        self.assertTrue(second["ok"])
        self.assertEqual(second["errors"], [])
        self.assertEqual(len(second["node_ids"]), 2)
        self.assertEqual(set(second["node_ids"]), {"once", "twice"})
        self.assertEqual(second["submitted"], ["twice"])
        self.assertEqual(second["reused"], ["once"])
        states = self.wait(["twice"])
        self.assertEqual(states["twice"]["status"], "done")

        time.sleep(0.2)
        self.assertEqual(
            (self.cwd / "count.txt").read_text(encoding="utf-8").split(),
            ["run"],
        )
        after = store.get_node("s", "c", "once")
        self.assertEqual(after["run_id"], before["run_id"])
        self.assertEqual(after.get("attempt"), before.get("attempt"))
        self.assertEqual(
            (self.cwd / "twice.txt").read_text(encoding="utf-8").strip(),
            "twice",
        )

    def test_same_id_different_parameters_rejected(self):
        original = {
            "node_id": "fixed",
            "label": "fixed",
            "prompt": "echo first >> trace.txt",
        }
        first = self.call([dict(original)])
        self.assertTrue(first["ok"])
        states = self.wait(["fixed"])
        self.assertEqual(states["fixed"]["status"], "done")
        before = store.get_node("s", "c", "fixed")
        self.assertEqual(
            (self.cwd / "trace.txt").read_text(encoding="utf-8").split(),
            ["first"],
        )

        changed = {
            "node_id": "fixed",
            "label": "fixed",
            "prompt": "echo second >> trace.txt; touch changed.txt",
        }
        try:
            result = self.call([changed])
        except ValueError:
            pass
        else:
            self.assertFalse(result["ok"])
            self.assertTrue(result["errors"])
            self.assertEqual(result["submitted"], [])

        time.sleep(0.2)
        after = store.get_node("s", "c", "fixed")
        self.assertEqual(after["run_id"], before["run_id"])
        self.assertEqual(after.get("attempt"), before.get("attempt"))
        self.assertEqual(after.get("prompt"), original["prompt"])
        self.assertEqual(
            (self.cwd / "trace.txt").read_text(encoding="utf-8").split(),
            ["first"],
        )
        self.assertFalse((self.cwd / "changed.txt").exists())

    def test_invalid_batches_raise_before_any_dispatch(self):
        cases = [
            ("duplicate_id", [
                {
                    "node_id": "canary",
                    "label": "canary",
                    "prompt": "touch ran_duplicate_id",
                },
                {"node_id": "dup", "label": "one", "prompt": "echo one"},
                {"node_id": "dup", "label": "two", "prompt": "echo two"},
            ]),
            ("missing_parent", [
                {
                    "node_id": "canary",
                    "label": "canary",
                    "prompt": "touch ran_missing_parent",
                },
                {
                    "node_id": "child",
                    "label": "child",
                    "prompt": "echo child",
                    "parent_ids": ["not-a-node"],
                },
            ]),
            ("cycle", [
                {
                    "node_id": "canary",
                    "label": "canary",
                    "prompt": "touch ran_cycle",
                },
                {
                    "node_id": "a",
                    "label": "a",
                    "prompt": "echo a",
                    "parent_ids": ["b"],
                },
                {
                    "node_id": "b",
                    "label": "b",
                    "prompt": "echo b",
                    "parent_ids": ["a"],
                },
            ]),
            ("same_artifact", [
                {
                    "node_id": "canary",
                    "label": "canary",
                    "prompt": "touch ran_same_artifact",
                },
                {
                    "node_id": "w1",
                    "label": "w1",
                    "prompt": "echo one >> shared.txt",
                    "artifacts": ["shared.txt"],
                },
                {
                    "node_id": "w2",
                    "label": "w2",
                    "prompt": "echo two >> shared.txt",
                    "artifacts": ["shared.txt"],
                },
            ]),
        ]
        for name, tasks in cases:
            with self.subTest(case=name):
                with self.assertRaises(ValueError):
                    self.call(tasks)
                time.sleep(0.2)
                self.assertEqual(self.canvas_node_ids(), [])
                self.assertFalse((self.cwd / f"ran_{name}").exists())
                self.assertFalse((self.cwd / "shared.txt").exists())

    def test_invalid_option_in_last_item_prevents_first_launch(self):
        base = dict(node_id="a", label="a", prompt=":")
        for option in (dict(background=False), dict(cli="bad-cli"), dict(cwd="/missing-dir"),
                       dict(max_retries=True), dict(deepseek_fresh=True), dict(idle_timeout=-1),
                       dict(artifacts=["./out"]), dict(verify_cmd="bad\0cmd")):
            with self.subTest(option=option), self.assertRaises(ValueError):
                self.call([dict(base, artifacts=["out"]), dict(base, node_id="b", **option)])
        self.assertEqual(self.canvas_node_ids(), [])

    def test_shared_context_applies_to_model_but_not_auto_local(self):
        task = dict(node_id="a", label="a", prompt="Review")
        args = dict(shared_context="important shared note")
        _, model = batch._draft(task, args)
        self.assertIn(args["shared_context"], model["prompt"])
        _, local = batch._draft(dict(task, prompt="git status --short"), args)
        self.assertEqual(local["prompt"], "git status --short")

    def test_parallel_cli_replays_only_start_one_job(self):
        payload = dict(self.base_args, tasks=[dict(node_id="unique", label="once",
                       prompt="echo once >> trace")])
        cmd = [sys.executable, str(Path(__file__).resolve().parents[1] / "cli_mesh.py"),
               "batch", "--file", "-"]
        processes = [subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      text=True) for _ in range(2)]
        for proc in processes:
            proc.stdin.write(json.dumps(payload))
            proc.stdin.close()
        replies = []
        for proc in processes:
            with proc:
                self.assertEqual(proc.wait(timeout=10), 0)
                replies.append(json.load(proc.stdout))
        self.assertCountEqual([r["submitted"] for r in replies], [[], ["unique"]])
        self.assertCountEqual([r["reused"] for r in replies], [[], ["unique"]])
        self.wait("unique")
        self.assertEqual((self.cwd / "trace").read_text().split(), ["once"])

    def test_partial_failure_replay_and_existing_parent(self):
        tasks = [dict(node_id=n, label=n, prompt=":") for n in ("a", "b", "c")]
        submit = scheduler.submit

        def fail_one(sid, cid, nid, **kw):
            if nid == "b":
                raise OSError("worker unavailable")
            return submit(sid, cid, nid, **kw)

        with patch.object(scheduler, "submit", side_effect=fail_one):
            result = self.call(tasks)
        self.assertFalse(result["ok"])
        self.assertEqual(result["node_ids"], ["a", "c"])
        self.assertEqual(result["errors"], [{"node_id": "b", "reason": "worker unavailable"}])
        retry = self.call(tasks)
        self.assertEqual(retry["submitted"], ["b"])
        self.assertEqual(retry["reused"], ["a", "c"])
        follow = self.call([dict(node_id="join", label="join", prompt=":",
                                 parent_ids=retry["node_ids"])])
        self.assertEqual(self.wait(follow["node_ids"])["join"]["status"], "done")

    def test_shared_context_not_concatenated_into_shell(self):
        shared = "touch shared_context_ran; echo leaked > leaked.txt"
        prompt = "echo task-output > body.txt"
        result = self.call(
            [{"node_id": "ctx", "label": "ctx", "prompt": prompt}],
            shared_context=shared,
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["errors"], [])
        states = self.wait(["ctx"])
        self.assertEqual(states["ctx"]["status"], "done",
                         states["ctx"].get("reason"))
        self.assertEqual(
            (self.cwd / "body.txt").read_text(encoding="utf-8").strip(),
            "task-output",
        )
        self.assertFalse((self.cwd / "shared_context_ran").exists())
        self.assertFalse((self.cwd / "leaked.txt").exists())
        meta = store.get_node("s", "c", "ctx")
        self.assertNotIn(shared, meta.get("prompt", ""))
        self.assertNotIn("shared_context_ran", meta.get("command", ""))


if __name__ == "__main__":
    unittest.main()

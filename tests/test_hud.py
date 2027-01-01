import datetime as dt
import json
import os
import shlex
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from core import agy_sync, codex_sync, history, hud, store


def iso(seconds=0):
    return dt.datetime.fromtimestamp(int(time.time()) + seconds, dt.timezone.utc).isoformat()


class HUDTests(unittest.TestCase):
    uid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.brain = self.root / "brain"
        self.codex = self.root / "codex" / "sessions"
        env = patch.dict(os.environ, CLI_MESH_HOME=str(self.root / "mesh"),
                         CLI_MESH_CODEX_SESSIONS=str(self.codex), CLI_MESH_AGY_BRAIN=str(self.brain),
                         CLI_MESH_CODEX_DB=str(self.root / "none"), CLI_MESH_AGY_DB=str(self.root / "none"))
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(codex_sync.reset_cache)
        self.addCleanup(agy_sync.reset_cache)

    def rows(self):
        return {s["id"]: s for s in hud.snapshot()["sessions"]}

    def add(self, sid="client", cid="main", nid="task-1", cli="deepseek", status="running", **meta):
        store.create_or_get_session(sid, title="同一标题", initiator="Kimi")
        store.create_canvas(sid, cid, canvas_id=cid)
        store.create_node(sid, cid, cli=cli, node_id=nid, status=status)
        return store.update_node(sid, cid, nid, **meta) if meta else store.get_node(sid, cid, nid)

    def sync(self, agent, *records):
        if agent == "codex":
            path = self.codex / f"rollout-2026-12-21-{self.uid}.jsonl"
        else:
            path = self.brain / self.uid / ".system_generated/logs/transcript.jsonl"
        path.parent.mkdir(exist_ok=True, parents=True)
        with path.open("a") as stream:
            for row in records:
                stream.write(json.dumps(row) + "\n")
        if agent == "codex":
            codex_sync.sync_codex_sessions()
        else:
            agy_sync.sync_antigravity_sessions()
        return self.rows()[agent + "_" + self.uid[:12]]

    def test_codex_solo_turns_abort_then_completion(self):
        t0 = iso(-70)
        s = self.sync("codex",
            dict(type="session_meta", timestamp=t0, payload=dict(id=self.uid, source="vscode")),
            dict(type="event_msg", timestamp=t0, payload=dict(type="task_started")),
            dict(type="event_msg", timestamp=iso(-69), payload=dict(type="user_message", message="raw instructions")),
            dict(type="event_msg", timestamp=iso(-2), payload=dict(type="token_count", info=dict(
                total_token_usage=dict(total_tokens=1200), model_context_window=1000,
                last_token_usage=dict(input_tokens=200, output_tokens=40)))))
        self.assertEqual((s["thread"], s["agent"], s["state"]), (self.uid, "codex", "run"))
        self.assertEqual((s["tokens"], s["context"], s["children"]), (1200, 24, []))
        self.assertEqual(s["startedAt"], hud._ms(t0))
        self.assertNotIn("raw instructions", json.dumps(s))
        end = iso(-1)
        s = self.sync("codex", dict(type="event_msg", timestamp=end, payload=dict(type="turn_aborted")))
        self.assertEqual((s["state"], s["endedAt"]), ("stop", hud._ms(end)))
        store.rename_session(s["id"], "业务复核")
        s = self.sync("codex", dict(type="event_msg", timestamp=iso(), payload=dict(type="task_started")))
        self.assertEqual((s["state"], s["project"], s["endedAt"]), ("run", "业务复核", None))
        self.assertEqual(self.sync("codex", dict(type="event_msg", timestamp=iso(),
                                               payload=dict(type="task_complete")))["state"], "done")

    def test_agy_solo_terminal_response_and_calibration(self):
        s = self.sync("agy", dict(type="USER_INPUT", created_at=iso(-5), content="private question"),
                      dict(type="PLANNER_RESPONSE", status="DONE", created_at=iso(-2),
                           tool_calls=[dict(name="some_tool")]))
        self.assertEqual((s["agent"], s["state"], s["thread"]), ("agy", "run", self.uid))
        self.assertNotIn("private question", str(s))
        store._atomic_write_json(store._session_dir(s["id"]) / "context_limit.json",
                                 {"model": "test", "limit": 1000})
        s = self.sync("agy", dict(type="PLANNER_RESPONSE", model="test", created_at=iso(),
                                  status="DONE", input_tokens=22, cache_read_tokens=80, output_tokens=8))
        self.assertEqual((s["state"], s["tokens"], s["context"]), ("done", 110, 11))

    def test_multicanvas_identical_names_live_old_worker_and_current_turn(self):
        old = iso(-7200)
        self.add(nid="root", status="done")
        self.add(cid="old", status="failed", ended_at=old)
        # A long-running worker from the previous turn is still executing.
        self.add(cid="parallel", cli="agy", worker_pid=os.getpid(), started_at=old)
        self.add(cid="main", cli="agy", run_id="one")
        self.add(sid="client2", cli="agy", run_id="two")
        a, b = (self.rows()[key] for key in ("client", "client2"))
        self.assertEqual(a["project"], b["project"])
        self.assertEqual((a["agent"], a["state"]), ("kimi", "run"))
        self.assertEqual([n["canvas"] for n in a["children"]], ["parallel", "main"])
        self.assertEqual({n["agent"] for n in a["children"]}, {"agy"})
        self.assertEqual(len({n["id"] for n in a["children"] + b["children"]}), 3)
        self.assertEqual(a["children"][-1]["node"], "task-1")
        before = a["children"][-1]
        store.update_node("client", "main", "task-1", run_id="retry", status="queued", started_at=None)
        retry = self.rows()["client"]["children"][-1]
        self.assertEqual((retry["id"], retry["runId"], retry["state"]), (before["id"], "retry", "queue"))

    def test_native_current_turn_supersedes_history_not_live_dispatch(self):
        s = self.sync("codex",
            dict(type="session_meta", timestamp=iso(-50), payload=dict(id=self.uid, source="vscode")),
            dict(type="event_msg", timestamp=iso(-35), payload=dict(type="user_message", message="private")),
            dict(type="response_item", timestamp=iso(-28),
                 payload=dict(type="function_call", name="spawn_agent", call_id="one", arguments="{}")))
        sid = s["id"]
        self.assertEqual([n["agent"] for n in s["children"]], ["codex"])
        self.add(sid, cid="main", status="failed", ended_at=iso(-25))
        self.add(sid, cid="parallel", worker_pid=os.getpid())
        s = self.sync("codex", dict(type="event_msg", timestamp=iso(-15), payload=dict(type="task_complete")),
                      dict(type="event_msg", timestamp=iso(-5), payload=dict(type="task_started")))
        self.assertEqual([n["canvas"] for n in s["children"]], ["parallel"])
        store.update_node(sid, "parallel", "task-1", status="done", ended_at=iso(), worker_pid=None)
        self.assertEqual(self.rows()[sid]["state"], "merge")

    def test_fallback_keeps_original_id_and_run_no_raw_logs_or_prompts(self):
        key = "client", "main", "task-1"
        self.add(*key, run_id="original", attempt=1, label="表头校验",
                 prompt="do not copy", reason="raw error", command="/Users/me/private")
        original, = self.rows()["client"]["children"]
        history.archive(*key, result=dict(status="failed", ended_at=iso(), usage=dict(total_tokens=100)))
        store.update_node(*key, cli="kimi", run_id="replacement", attempt=2, status="queued",
                          fallback_from="deepseek", fallback_reason="private reason")
        with patch.object(Path, "read_bytes", side_effect=AssertionError("no log reads")):
            first, second = self.rows()["client"]["children"]
        self.assertEqual((first["id"], first["runId"], first["state"], first["tokens"]),
                         (original["id"], "original", "passed", 100))
        self.assertEqual((second["agent"], second["handoffFrom"], second["state"]),
                         ("kimi", first["id"], "queue"))
        self.assertNotEqual(first["id"], second["id"])
        store.update_node(*key, status="done", ended_at=iso(), usage={"source": "estimated", "total_tokens": 12})
        result = self.rows()["client"]
        self.assertEqual(result["state"], "done")
        self.assertIsNone(result["children"][-1]["tokens"])
        self.assertNotRegex(str(result), r"do not copy|raw error|/Users|private reason")

    def test_attention_states_and_review_decision_time(self):
        cases = [("review", {}, "wait"), ("blocked", {}, "error"),
                 ("unknown", {}, "unknown"), ("queued", {}, "queue"),
                 ("failed", {"verification_issue": {"kind": "artifacts_changed"}}, "verify"),
                 ("failed", {"partial_check": {"at": iso()}}, "verify"),
                 ("failed", {}, "error"), ("cancelled", {}, "stop")]
        for i, (status, meta, expected) in enumerate(cases):
            sid = f"client{i}"
            self.add(sid, status=status, **meta)
            row = self.rows()[sid]
            self.assertEqual((row["state"], row["children"][0]["state"]), (expected, expected))
        decided = iso(-3)
        store.update_node("client0", "main", "task-1", status="done", ended_at=iso(-90),
                          decision={"action": "approve", "decided_at": decided})
        approved = self.rows()["client0"]
        self.assertEqual((approved["state"], approved["endedAt"]), ("done", hud._ms(decided)))

    def test_followup_receipt_is_not_a_reply_and_does_not_create_canvas(self):
        before = self.sync("codex",
            dict(type="session_meta", timestamp=iso(-60), payload=dict(id=self.uid, source="vscode")),
            dict(type="event_msg", timestamp=iso(-30), payload=dict(type="user_message", message="sensitive")),
            dict(type="response_item", timestamp=iso(-20), payload=dict(type="function_call",
                 name="followup_task", call_id="again", arguments=dict(target="helper", message="private"))),
            dict(type="response_item", timestamp=iso(-19), payload=dict(type="function_call_output",
                 call_id="again", output="{}")))
        child, = before["children"]
        self.assertEqual((child["agent"], child["state"], child["node"]), ("codex", "run", ""))
        text = "Message Type: FINAL_ANSWER\nTask name: /root\nSender: /root/helper\nPayload:\nprivate reply"
        after = self.sync("codex", dict(type="response_item", timestamp=iso(-10),
            payload=dict(type="agent_message", author="/root/helper", recipient="/root", content=text)))
        self.assertEqual((after["children"][0]["id"], after["children"][0]["state"]), (child["id"], "done"))
        self.assertNotRegex(str(after), "private|helper|sensitive")
        self.assertFalse(store.get_session_detail(after["id"])["canvases"])

    def test_old_review_survives_new_turn_and_does_not_override_it(self):
        old = iso(-3 * 86400)
        sid = "codex_" + self.uid[:12]
        self.add(sid, "previous", status="review", started_at=old, ended_at=old)
        self.assertEqual(self.rows()[sid]["children"][0]["state"], "wait")
        s = self.sync("codex",
            dict(type="session_meta", timestamp=old, payload=dict(id=self.uid, source="vscode")),
            dict(type="event_msg", timestamp=iso(-10), payload=dict(type="user_message", message="current")))
        self.assertEqual((s["state"], s["children"][0]["state"]), ("run", "wait"))
        self.assertNotIn("current", s["project"])
        self.assertIn("月", s["project"])

    def test_agy_exact_worker_match_only_and_original_still_accessible(self):
        prompt = "private\nCLI_MESH_ANSWER_BEGIN CLI_MESH_ANSWER_END"
        command = shlex.join(["agy", "--output-format", "text", "-p", prompt])
        native = self.sync("agy", dict(type="USER_INPUT", created_at=iso(-10),
                           content=f"<USER_REQUEST>{prompt}</USER_REQUEST>"))
        self.add(cli="agy", run_id="worker", started_at=iso(-12), executed_command=command + "x")
        self.assertEqual(len(self.rows()), 2)
        store.update_node("client", "main", "task-1", executed_command=command)
        self.assertEqual(list(self.rows()), ["client"])
        self.assertNotIn("_request", str(self.rows()))
        self.assertTrue(store.get_session_detail(native["id"])["session"])
        store.update_node("client", "main", "task-1", started_at=iso(-1200))
        self.assertEqual(len(self.rows()), 2)

    def test_empty_canvas_is_idle_and_old_completed_sessions_remain_pinnable(self):
        store.create_or_get_session("empty", title="空画布")
        store.create_canvas("empty", "main", canvas_id="main")
        self.assertTrue(self.rows()["empty"]["idle"])
        end = iso(-4 * 86400)
        self.add(status="done", started_at=iso(-4 * 86400 - 10), ended_at=end)
        old = self.rows()["client"]
        self.assertEqual((old["state"], old["endedAt"], old["children"]), ("done", hud._ms(end), []))

    def test_stale_or_missing_entries_are_not_live_and_do_not_leak(self):
        self.assertEqual(hud.snapshot(), {"sessions": []})
        sid = "sk-private-user"
        self.add(sid, nid="sk-node", label="API Key: unsafe", prompt="private", run_id="sk-run")
        store.rename_session(sid, "包含路径 /Users/me/private")
        with patch.object(hud.time, "time", return_value=time.time() + 24 * 3600):
            row, = self.rows().values()
        self.assertNotIn(row["state"], hud._LIVE)
        self.assertNotRegex(str(row), r"sk-|private|unsafe|/Users")
        (store._session_dir(sid) / "session.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.rows(), {})

    def test_incremental_cache_refresh_and_read_only(self):
        self.add()
        folder = store.get_home()
        before = {p: p.stat().st_mtime_ns for p in folder.rglob("*")}
        rows = self.rows()
        rows["client"]["children"][0]["job"] = "changed"
        with patch.object(store, "_read_json", side_effect=AssertionError("unnecessary reread")):
            self.assertNotIn("changed", str(self.rows()))
        self.assertEqual({p: p.stat().st_mtime_ns for p in folder.rglob("*")}, before)
        # Separate process writers do not share the in-process change counter.
        with patch.object(store, "notify_change"):
            store.update_node("client", "main", "task-1", status="done", ended_at=iso())
        self.assertEqual(self.rows()["client"]["state"], "done")


if __name__ == "__main__":
    unittest.main()

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import agy_sync, codex_sync, store, usage


class SoloUsageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.codex = root / "codex" / "sessions"
        self.agy = root / "brain"
        env = patch.dict(os.environ, CLI_MESH_HOME=str(root / "mesh"),
                         CLI_MESH_CODEX_SESSIONS=str(self.codex), CLI_MESH_AGY_BRAIN=str(self.agy),
                         CLI_MESH_CODEX_DB=str(root / "none"), CLI_MESH_AGY_DB=str(root / "none"))
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(codex_sync.reset_cache)
        self.addCleanup(agy_sync.reset_cache)
        self.uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        self.rollout = self.codex / f"rollout-2026-12-21-{self.uuid}.jsonl"
        self.sid = "codex_" + self.uuid[:12]

    def append(self, path, *rows):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as stream:
            for row in rows:
                key = "timestamp" if path == self.rollout else "created_at"
                stream.write(json.dumps({key: "2026-12-21T04:00:00Z", **row}) + "\n")

    def test_codex_pending_metered_then_delegated(self):
        self.append(self.rollout,
                    dict(type="session_meta", payload=dict(id=self.uuid, source="vscode")),
                    dict(type="response_item", payload=dict(type="message", role="user",
                         content=[dict(text="只问一个普通问题")])),
                    dict(type="response_item", payload=dict(type="function_call", name="exec_command")))
        stats = codex_sync.sync_codex_sessions()
        self.assertEqual((stats["synced_sessions"], stats["synced_canvases"], stats["synced_nodes"]), (1, 0, 0))
        self.assertIsNone(store.list_sessions()[0]["controller_usage"])
        store.toggle_pin(self.sid, True)
        store.rename_session(self.sid, "自定义")
        delta = dict(type="token_usage_record", payload=dict(model="gpt", usage=dict(
            input_tokens=100, cached_input_tokens=40, output_tokens=13, total_tokens=113)))
        self.append(self.rollout, delta, dict(type="event_msg", payload=dict(
            type="token_count", info=dict(total_token_usage=delta["payload"]["usage"]))))
        self.assertTrue(codex_sync.sync_codex_sessions()["changed"])
        self.assertFalse(codex_sync.sync_codex_sessions()["changed"])
        data = usage.report(self.sid)
        self.assertTrue(data["controller_only"])
        self.assertEqual(data["controller_usage"]["total_tokens"], 113)
        self.assertEqual(data["controller_usage"], store.list_sessions()[0]["controller_usage"])
        self.assertEqual((data["runs"], data["actual_tokens"], data["unmeasured"]), (0, 0, 0))
        self.append(self.rollout, delta)
        self.assertTrue(codex_sync.sync_codex_sessions()["changed"])
        self.assertEqual(store.list_sessions()[0]["controller_usage"]["total_tokens"], 226)
        self.append(self.rollout,
                    dict(type="event_msg", payload=dict(type="user_message", message="再找人复核")),
                    dict(type="response_item", payload=dict(type="function_call", name="spawn_agent",
                                                           call_id="agent1", arguments="{}")))
        codex_sync.sync_codex_sessions()
        session, = store.list_sessions()
        self.assertTrue(session["pinned"])
        self.assertEqual(session["title"], "自定义")
        self.assertEqual(session["current_canvas_id"], "turn_002")
        data = usage.report(self.sid)
        self.assertFalse(data["controller_only"])
        self.assertEqual(data["runs"], 1)
        self.assertEqual(data["controller_usage"]["total_tokens"], 226)

    def test_ignore_non_controller_and_setup_only(self):
        for source in ("exec", {"subagent": {"other": "helper"}}, "vscode"):
            with self.subTest(source=source):
                msg = "# AGENTS.md instructions" if source == "vscode" else "worker"
                path = self.codex / f"{len(list(self.codex.glob('*.jsonl')))}.jsonl"
                self.append(path, dict(type="session_meta", payload=dict(id=self.uuid, source=source)),
                            dict(type="event_msg", payload=dict(type="user_message", message=msg)))
                self.assertIsNone(codex_sync.parse_rollout(path))

    def test_agy_chat_and_native_child_exclusion(self):
        def log(uid):
            return self.agy / uid / ".system_generated/logs/transcript.jsonl"
        child = "bbbbbbbb-cccc-dddd-eeee-ffffffffffff"
        question = dict(type="USER_INPUT", content="<USER_REQUEST>日常对话</USER_REQUEST>")
        answer = dict(type="PLANNER_RESPONSE", model="gemini", input_tokens=12,
                      cache_read_tokens=80, output_tokens=8)
        self.append(log(self.uuid), question, answer, question, answer)
        self.append(log(child), dict(type="SYSTEM_MESSAGE", content="internal"), answer)
        stats = agy_sync.sync_antigravity_sessions()
        self.assertEqual(stats["synced_sessions"], 1)
        session, = store.list_sessions()
        self.assertEqual(session["title"], "日常对话")
        self.assertEqual(session["canvas_count"], 0)
        self.assertEqual(session["controller_usage"]["input_tokens"], 184)
        data = usage.report("agy_" + self.uuid[:12])
        self.assertEqual(session["controller_usage"], data["controller_usage"])
        self.assertTrue(data["controller_only"])
        self.assertEqual(data["controller_usage"]["total_tokens"], 200)
        self.assertEqual(data["tasks"], [])

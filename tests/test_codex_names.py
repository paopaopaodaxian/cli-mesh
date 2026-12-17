import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import codex_sync, store


class CodexNameTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.sessions = root / "codex" / "sessions"
        self.sessions.mkdir(parents=True)
        self.db = self.sessions.parent / "state_1.sqlite"
        patched = mock.patch.dict(
            os.environ,
            {
                "CLI_MESH_HOME": str(root / "mesh"),
                "CLI_MESH_CODEX_SESSIONS": str(self.sessions),
                "CLI_MESH_CODEX_DB": str(self.db),
            },
        )
        patched.start()
        self.addCleanup(patched.stop)
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(codex_sync.reset_cache)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, title TEXT, name TEXT, updated_at INTEGER)")
            conn.commit()

    def _put_thread(self, tid, title, name, updated_at=1):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("INSERT OR REPLACE INTO threads VALUES (?, ?, ?, ?)", (tid, title, name, updated_at))
            conn.commit()

    def test_nonempty_name_beats_first_sentence_without_truncation(self):
        tid = "aaa111222333-4444-5555-6666-777777777777"
        name = "完整名称" + "长" * 60
        self._put_thread(tid, "首句标题\n后续内容", name)
        self.assertGreater(len(name), 48)
        self.assertEqual(store.lookup_client_title(f"codex_{tid[:12]}"), name)
        self.assertEqual(store.infer_active_session_from_db("codex"), (f"codex_{tid[:12]}", name))

    def test_sync_uses_updated_name_and_preserves_manual_rename(self):
        first = "aaa111222333-4444-5555-6666-777777777777"
        second = "bbb111222333-4444-5555-6666-777777777777"
        sid_a, sid_b = f"codex_{first[:12]}", f"codex_{second[:12]}"
        self._put_thread(first, "首句A", "初始名称A")
        self._put_thread(second, "首句B", "初始名称B", 2)
        store.create_or_get_session(sid_a, title="临时A", initiator="Codex")
        store.create_or_get_session(sid_b, title="临时B", initiator="Codex")
        codex_sync.sync_codex_sessions()
        self.assertEqual(store.get_session_detail(sid_a)["session"]["title"], "初始名称A")
        store.rename_session(sid_b, "手动名称B")
        self._put_thread(first, "首句A", "更新名称A")
        self._put_thread(second, "首句B", "数据库新名称B", 2)
        codex_sync.sync_codex_sessions()
        self.assertEqual(store.get_session_detail(sid_a)["session"]["title"], "更新名称A")
        self.assertEqual(store.get_session_detail(sid_b)["session"]["title"], "手动名称B")

    def test_blank_name_uses_last_valid_index_name_and_ignores_bad_tail(self):
        tid = "ccc111222333-4444-5555-6666-777777777777"
        self._put_thread(tid, "首句标题", "  \n")
        rows = [
            {"id": tid, "thread_name": "旧索引名"},
            {"id": tid, "thread_name": "最终索引名"},
            {"id": tid, "thread_name": "  "},
            {"id": "another-thread", "thread_name": "其他会话"},
        ]
        index = self.db.with_name("session_index.jsonl")
        index.write_text(
            "\n".join(json.dumps(row) for row in rows) + "\n{损坏\n", encoding="utf-8"
        )
        self.assertEqual(store.lookup_client_title(f"codex_{tid[:12]}"), "最终索引名")
        self.assertEqual(store.infer_active_session_from_db("codex"), (f"codex_{tid[:12]}", "最终索引名"))

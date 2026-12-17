import contextlib
import io
import os
import tempfile
import unittest
from unittest import mock

import cli_mesh
from core import mcp_server, store


SESSION_ID = "01234567-89ab-4cde-8fab-012345678901"
ROOT_LABEL = "默认根任务"


class DefaultBoardTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.environment = mock.patch.dict(os.environ, {"CLI_MESH_HOME": self.home.name})
        self.environment.start()
        self.addCleanup(self.environment.stop)

        self.lookup_title = mock.patch.object(
            store, "lookup_client_title", return_value="虚构客户端会话"
        )
        self.lookup_title.start()
        self.addCleanup(self.lookup_title.stop)

    def create(self, initiator="codex", **extra):
        arguments = {
            "initiator": initiator,
            "session_id": SESSION_ID,
            "root_label": ROOT_LABEL,
        }
        arguments.update(extra)
        return mcp_server._handle_tool_call("create_canvas", arguments)

    def assert_result(self, result, canvas_id):
        self.assertIsInstance(result, dict)
        self.assertIsInstance(result["session"], dict)
        self.assertIsInstance(result["canvas"], dict)
        self.assertEqual(canvas_id, result["canvas"]["canvas_id"])

    def assert_default_board(self, initiator):
        for canvas_name in (None, "第一块画布", "改名后的画布"):
            arguments = {} if canvas_name is None else {"canvas_name": canvas_name}
            with self.subTest(initiator=initiator, canvas_name=canvas_name):
                self.assert_result(self.create(initiator, **arguments), "main")

        detail = store.get_session_detail(store.normalize_session_id(SESSION_ID, initiator))
        self.assertEqual(len(detail["canvases"][0]["nodes"]), 1)
        self.assertEqual(["main"], [c["canvas_id"] for c in detail["canvases"]])
        self.assertEqual(detail["canvases"][0]["nodes"][0]["label"], ROOT_LABEL)

    def test_codex_reuses_default_main(self):
        self.assert_default_board("codex")

    def test_agy_reuses_default_main(self):
        self.assert_default_board("agy")

    def test_explicit_canvas_id_stays_isolated(self):
        self.assert_result(self.create(), "main")
        self.assert_result(self.create(canvas_id="explicit-board", canvas_name="独立画布",
                                       root_label="独立根任务"), "explicit-board")
        sid = store.normalize_session_id(SESSION_ID, "codex")
        detail = store.get_session_detail(sid)
        self.assertEqual({c["canvas_id"]: c["nodes"][0]["label"] for c in detail["canvases"]},
                         {"main": ROOT_LABEL, "explicit-board": "独立根任务"})

    def test_cli_and_mcp_share_main_and_reject_duplicate_work(self):
        for owner in ("codex", "agy"):
            sid = self.create(owner)["session"]["session_id"]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli_mesh.main(["new-canvas", "--initiator", owner,
                                               "--session-id", SESSION_ID]), 0)
                self.assertEqual(cli_mesh.main(["record-node", "--session-id", sid,
                                                "--node-id", "check", "--label", "本地检查"]), 0)
            self.assertEqual(store.get_node(sid,"main","check")["label"], "本地检查")
            with self.assertRaises(ValueError):
                store.create_node(sid,"main",node_id="check")

    def test_dispatch_without_explicit_canvas(self):
        for owner in ("codex", "agy"):
            sid = self.create(owner)["session"]["session_id"]
            reply = mcp_server._handle_tool_call("dispatch_cli", {
                "session_id":sid, "cli":"shell", "prompt":"echo success", "label":"检查",
                "cwd":self.home.name, "parent_ids":["root"], "node_id":"local"
            })
            self.assertEqual(reply["node"]["status"], "done")
            self.assertEqual(store.get_node(sid, "main", "local")["parent_ids"], ["root"])


if __name__ == "__main__":
    unittest.main()

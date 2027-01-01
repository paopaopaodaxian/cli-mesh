"""HTTP regression for the HUD and the existing canvas on the same server."""

import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from core import server, store


class HUDHTTPTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp)
        self.enterContext(patch.dict(os.environ, CLI_MESH_HOME=temp, CLI_MESH_DISABLE_AGY_SYNC="1"))
        # Binding a request handler directly skips native sync and worker startup.
        httpd = server.create_server("127.0.0.1", 0)
        self.addCleanup(httpd.server_close)
        thread = threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(httpd.shutdown)
        self.address = httpd.server_address

    def get(self, path, mime, status=200):
        connection = http.client.HTTPConnection(*self.address, timeout=3)
        try:
            connection.request("GET", path)
            with connection.getresponse() as response:
                body = response.read()
                self.assertEqual(response.status, status, path)
                self.assertEqual(response.headers.get_content_type(), mime, path)
                self.assertEqual(int(response.headers["Content-Length"]), len(body), path)
                return response.headers, body
        finally:
            connection.close()

    def test_live_projection_only(self):
        headers, body = self.get("/api/hud", "application/json")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(json.loads(body), {"sessions": []})
        store.create_or_get_session("example", "订单导出", "Codex")
        store.create_canvas("example", "任务", canvas_id="main")
        key = ("example", "main", "task1")
        store.create_node(*key[:2], node_id=key[2], cli="agy", label="金额校验",
                          prompt="private-instructions", command="private-command",
                          cwd=str(self.root), status="running")
        store.append_log(*key, "private-log")
        for state in ("run", "done"):
            with self.subTest(state=state):
                if state == "done":
                    store.update_node(*key, status="done", ended_at=store.utc_now_iso())
                _, body = self.get("/api/hud", "application/json")
                self.assertNotIn(b"private-", body)
                self.assertNotIn(str(self.root).encode(), body)
                group, = json.loads(body)["sessions"]
                task, = group["children"]
                self.assertEqual((group["id"], group["agent"], group["state"]), ("example", "codex", state))
                self.assertEqual((task["canvas"], task["node"], task["agent"], task["state"]),
                                 ("main", "task1", "agy", state))

    def test_hud_and_original_canvas(self):
        web = server.WEB_INDEX_PATH.parent
        _, canvas = self.get("/", "text/html")
        self.assertEqual(canvas, (web / "index.html").read_bytes())
        self.assertEqual(self.get("/index.html", "text/html")[1], canvas)
        self.assertIn(b'href="/hud"', canvas)
        self.assertIn(b'src="/board.js"', canvas)
        self.assertEqual(self.get("/board.js", "text/javascript")[1], (web / "board.js").read_bytes())
        _, page = self.get("/hud", "text/html")
        self.assertEqual(page, (web / "hud.html").read_bytes())
        self.assertEqual(self.get("/hud.html", "text/html")[1], page)
        self.assertNotEqual(page, canvas)
        for name, mime in (("hud.js", "text/javascript"), ("hud-model.js", "text/javascript"),
                           ("hud-flight.js", "text/javascript"), ("hud.css", "text/css"),
                           ("hud-icon.png", "image/png")):
            with self.subTest(name=name):
                self.assertIn(f'"/{name}"'.encode(), page)
                headers, body = self.get("/" + name, mime)
                filename = "cli-mesh.png" if name == "hud-icon.png" else name
                self.assertEqual(body, (web / filename).read_bytes())
                self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
                self.assertEqual(headers["Cache-Control"], "no-cache")

    def test_unlisted_assets_are_not_served(self):
        # The files exist beside the HTML. Checking missing files alone would
        # not catch a regression to serving an entire directory.
        with patch.object(server, "WEB_INDEX_PATH", self.root / "index.html"):
            for name in ("hud-private.js", "hud-private.css", "hud-private.png", "private.html"):
                with self.subTest(name=name):
                    (self.root / name).write_bytes(b"fixture-not-public")
                    _, body = self.get("/" + name, "application/json", status=404)
                    self.assertNotIn(b"fixture-not-public", body)


if __name__ == "__main__":
    unittest.main()

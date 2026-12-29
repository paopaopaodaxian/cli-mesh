"""Tests for core.change_evidence (diff013)."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import change_evidence as ce


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class ChangeEvidenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.cwd = self.root / "work"
        self.cwd.mkdir()

    def tearDown(self) -> None:
        # Restore permissions so TemporaryDirectory can clean up.
        for path in self.root.rglob("*"):
            try:
                if not path.is_symlink():
                    os.chmod(path, 0o700 if path.is_dir() else 0o600)
            except OSError:
                pass
        self._tmp.cleanup()

    def test_modified_added_deleted_unchanged_and_unrelated(self) -> None:
        (self.cwd / "mod.txt").write_text("one\ntwo\n", encoding="utf-8")
        (self.cwd / "gone.txt").write_text("bye\n", encoding="utf-8")
        (self.cwd / "same.txt").write_text("same\n", encoding="utf-8")
        (self.cwd / "unrelated.txt").write_text("before\n", encoding="utf-8")
        before_text = "one\ntwo\n"
        before_mod_hash = _sha(before_text.encode())

        before = ce.snapshot(str(self.cwd), [
            "mod.txt", "gone.txt", "same.txt", "new.txt", "missing.txt",
        ])
        # Snapshot is read-only and in-memory.
        self.assertEqual(sorted(p.name for p in self.cwd.iterdir()),
                         ["gone.txt", "mod.txt", "same.txt", "unrelated.txt"])

        (self.cwd / "mod.txt").write_text("one\nTWO\n", encoding="utf-8")
        (self.cwd / "gone.txt").unlink()
        (self.cwd / "new.txt").write_text("hello\n", encoding="utf-8")
        (self.cwd / "unrelated.txt").write_text("after\n", encoding="utf-8")

        result = ce.finish(str(self.cwd), before)
        self.assertEqual(set(result), {"files", "diff", "truncated"})
        self.assertIs(result["truncated"], False)
        json.dumps(result, ensure_ascii=False)

        files = {item["path"]: item for item in result["files"]}
        self.assertEqual(set(files), {
            "mod.txt", "gone.txt", "same.txt", "new.txt", "missing.txt",
        })
        self.assertNotIn("unrelated.txt", files)
        self.assertNotIn("unrelated", result["diff"])

        self.assertEqual(files["mod.txt"]["status"], "modified")
        self.assertEqual(files["mod.txt"]["before_sha256"], before_mod_hash)
        self.assertEqual(files["mod.txt"]["after_sha256"],
                         _sha("one\nTWO\n".encode()))
        self.assertEqual(files["gone.txt"]["status"], "deleted")
        self.assertEqual(files["gone.txt"]["before_sha256"],
                         _sha("bye\n".encode()))
        self.assertIsNone(files["gone.txt"]["after_sha256"])
        self.assertEqual(files["same.txt"]["status"], "unchanged")
        self.assertEqual(files["same.txt"]["before_sha256"],
                         files["same.txt"]["after_sha256"])
        self.assertEqual(files["new.txt"]["status"], "added")
        self.assertIsNone(files["new.txt"]["before_sha256"])
        self.assertEqual(files["new.txt"]["after_sha256"],
                         _sha("hello\n".encode()))
        self.assertEqual(files["missing.txt"]["status"], "missing")

        diff = result["diff"]
        self.assertIn("--- a/mod.txt", diff)
        self.assertIn("+++ b/mod.txt", diff)
        self.assertIn("-two\n+TWO", diff)
        self.assertIn("--- a/gone.txt", diff)
        self.assertIn("-bye\n", diff)
        self.assertIn("--- a/new.txt", diff)
        self.assertIn("+hello\n", diff)
        self.assertNotIn("same\n", diff)

    def test_dirty_baseline_and_untracked_new_file(self) -> None:
        # A pre-existing modification relative to any VCS state is the baseline.
        (self.cwd / "dirty.txt").write_text("dirty-v1\n", encoding="utf-8")
        before = ce.snapshot(str(self.cwd), ["dirty.txt", "untracked.txt"])
        self.assertEqual(ce.finish(str(self.cwd), before)["files"][0]["status"],
                         "unchanged")
        (self.cwd / "dirty.txt").write_text("dirty-v2\n", encoding="utf-8")
        (self.cwd / "untracked.txt").write_text("fresh\n", encoding="utf-8")
        result = ce.finish(str(self.cwd), before)
        statuses = [item["status"] for item in result["files"]]
        self.assertEqual(statuses, ["modified", "added"])
        self.assertIn("+fresh", result["diff"])

    def test_escape_symlink_special_and_credentials_are_rejected(self) -> None:
        outside = self.root / "outside.txt"
        outside.write_text("secret-outside\n", encoding="utf-8")
        (self.cwd / "real.txt").write_text("inside\n", encoding="utf-8")
        (self.cwd / "link.txt").symlink_to(outside)
        (self.cwd / "linkdir").symlink_to(self.root)
        (self.cwd / "adir").mkdir()
        (self.cwd / ".env").write_text("TOKEN=secret-env\n", encoding="utf-8")
        (self.cwd / ".env.local").write_text("TOKEN=secret-local\n",
                                             encoding="utf-8")
        sub = self.cwd / "sub"
        sub.mkdir()
        (sub / ".env").write_text("TOKEN=secret-sub\n", encoding="utf-8")

        paths = [
            "../outside.txt",
            str(outside),
            "link.txt",
            "linkdir/outside.txt",
            "adir",
            ".env",
            ".env.local",
            "sub/.env",
            "real.txt",
        ]
        if hasattr(os, "mkfifo"):
            fifo = self.cwd / "pipe"
            os.mkfifo(fifo)
            paths.append("pipe")

        before = ce.snapshot(str(self.cwd), paths)
        result = ce.finish(str(self.cwd), before)
        files = {item["path"]: item for item in result["files"]}

        self.assertEqual(files["../outside.txt"]["status"], "rejected")
        self.assertEqual(files[str(outside)]["status"], "rejected")
        self.assertEqual(files["link.txt"]["status"], "rejected")
        self.assertEqual(files["linkdir/outside.txt"]["status"], "rejected")
        self.assertEqual(files["adir"]["status"], "rejected")
        self.assertEqual(files[".env"]["status"], "rejected")
        self.assertEqual(files[".env.local"]["status"], "rejected")
        self.assertEqual(files["sub/.env"]["status"], "rejected")
        if "pipe" in files:
            self.assertEqual(files["pipe"]["status"], "rejected")
        self.assertEqual(files["real.txt"]["status"], "unchanged")

        for name in ("../outside.txt", "link.txt", "linkdir/outside.txt",
                     ".env", ".env.local", "sub/.env"):
            self.assertIsNone(files[name]["before_sha256"])
            self.assertIsNone(files[name]["after_sha256"])
        for text in ("secret-outside", "secret-env", "secret-local",
                     "secret-sub"):
            self.assertNotIn(text, result["diff"])
        self.assertEqual(result["diff"], "")

    def test_binary_and_large_files_have_status_only(self) -> None:
        binary = self.cwd / "blob.bin"
        binary.write_bytes(b"\x00\x01old-binary")
        large = self.cwd / "large.txt"
        large.write_text("A" * (1024 * 1024 + 10), encoding="utf-8")
        before = ce.snapshot(str(self.cwd), ["blob.bin", "large.txt"])

        binary.write_bytes(b"\x00\x02new-binary")
        large.write_text("B" * (1024 * 1024 + 10), encoding="utf-8")
        result = ce.finish(str(self.cwd), before)
        files = {item["path"]: item for item in result["files"]}

        self.assertEqual(files["blob.bin"]["status"], "binary")
        self.assertIsNotNone(files["blob.bin"]["before_sha256"])
        self.assertIsNotNone(files["blob.bin"]["after_sha256"])
        self.assertNotEqual(files["blob.bin"]["before_sha256"],
                            files["blob.bin"]["after_sha256"])
        self.assertEqual(files["large.txt"]["status"], "too_large")
        self.assertIsNotNone(files["large.txt"]["before_sha256"])
        self.assertIsNotNone(files["large.txt"]["after_sha256"])
        self.assertIs(result["truncated"], True)
        self.assertEqual(result["diff"], "")

    def test_diff_is_capped_at_24000_characters(self) -> None:
        first = self.cwd / "first.txt"
        second = self.cwd / "second.txt"
        first.write_text("".join(f"old-{i}\n" for i in range(5000)),
                         encoding="utf-8")
        second.write_text("start\n", encoding="utf-8")
        before = ce.snapshot(str(self.cwd), ["first.txt", "second.txt"])

        first.write_text("".join(f"new-{i}\n" for i in range(5000)),
                         encoding="utf-8")
        second.write_text("start\nchanged\n", encoding="utf-8")
        result = ce.finish(str(self.cwd), before)

        self.assertIs(result["truncated"], True)
        self.assertLessEqual(len(result["diff"]), 24000)
        self.assertGreater(len(result["diff"]), 23900)
        statuses = {item["path"]: item["status"] for item in result["files"]}
        self.assertEqual(statuses, {"first.txt": "modified",
                                    "second.txt": "modified"})
        self.assertTrue(all(item["after_sha256"] for item in result["files"]))

    @unittest.skipIf(not hasattr(os, "geteuid") or os.geteuid() == 0,
                     "permission tests require a non-root POSIX user")
    @unittest.skipIf(os.name == "nt", "POSIX permission semantics required")
    def test_unreadable_file_is_reported_clearly(self) -> None:
        path = self.cwd / "locked.txt"
        path.write_text("hidden\n", encoding="utf-8")
        os.chmod(path, 0)
        before = ce.snapshot(str(self.cwd), ["locked.txt"])
        result = ce.finish(str(self.cwd), before)
        item = result["files"][0]
        self.assertEqual(item["status"], "unreadable")
        self.assertIsNone(item["before_sha256"])
        self.assertIsNone(item["after_sha256"])
        self.assertEqual(result["diff"], "")
        self.assertNotIn("hidden", json.dumps(result))

    def test_malformed_baseline_is_safe(self) -> None:
        for value in (None, [], "bad", {}, {"entries": "bad"}):
            result = ce.finish(str(self.cwd), value)
            self.assertEqual(result, {"files": [], "diff": "",
                                      "truncated": False})

    def test_no_trailing_newline_diff_remains_readable(self) -> None:
        path = self.cwd / "noeol.txt"
        path.write_text("old", encoding="utf-8")
        before = ce.snapshot(str(self.cwd), ["noeol.txt"])
        path.write_text("new", encoding="utf-8")
        result = ce.finish(str(self.cwd), before)
        self.assertEqual(result["files"][0]["status"], "modified")
        self.assertTrue(result["diff"].endswith("\n"))
        self.assertIn("-old", result["diff"])
        self.assertIn("+new", result["diff"])


if __name__ == "__main__":
    unittest.main()

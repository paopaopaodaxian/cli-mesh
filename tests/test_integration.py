import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from core import review, runner, store


class IntegrationWorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.source = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.addCleanup(self.source.cleanup)
        self.repo = Path(self.source.name)
        env = mock.patch.dict(os.environ, {"CLI_MESH_HOME": self.home.name})
        env.start()
        self.addCleanup(env.stop)
        self.git("init", "-q")
        (self.repo / "README.md").write_text("initial\n", encoding="utf-8")
        self.git("add", "README.md")
        self.git("-c", "user.name=CLI Mesh Test", "-c",
                 "user.email=cli-mesh@example.invalid", "commit", "-q", "-m", "initial")
        store.create_or_get_session("s", "t", "shell")
        store.create_canvas("s", "x", canvas_id="c")

    def git(self, *args):
        return subprocess.run(
            ["git", *args], cwd=self.repo, check=True,
            capture_output=True, text=True,
        ).stdout

    def isolated(self, node_id, filename, content):
        node = runner.run_node(
            session_id="s", canvas_id="c", node_id=node_id, cwd=str(self.repo),
            cli="shell", label=node_id, prompt=f"printf {content} > {filename}",
            workspace_mode="isolated", artifacts=[filename],
        )
        self.assertEqual(node["status"], "done", node.get("reason"))
        copy = Path(node["workspace"]["path"])
        self.assertNotEqual(copy, self.repo)
        self.assertEqual((copy / filename).read_text(encoding="utf-8"), content)
        self.assertFalse((self.repo / filename).exists())
        return node

    def integration(self, verify_cmd="test -f a.txt && test -f b.txt"):
        return runner.run_node(
            session_id="s", canvas_id="c", node_id="merge", cwd=str(self.repo),
            cli="shell", label="merge", prompt=":", parent_ids=["a", "b"],
            workspace_mode="integration", verify_cmd=verify_cmd,
        )

    def parents(self, filename_a="a.txt", filename_b="b.txt"):
        self.isolated("a", filename_a, "A")
        self.isolated("b", filename_b, "B")

    def test_approve_applies_verified_files_as_uncommitted(self):
        self.parents()
        node = self.integration()
        self.assertEqual(node["status"], "review", node.get("reason"))
        copy = Path(node["workspace"]["path"])
        self.assertEqual((copy / "a.txt").read_text(encoding="utf-8"), "A")
        self.assertEqual((copy / "b.txt").read_text(encoding="utf-8"), "B")
        self.assertFalse((self.repo / "a.txt").exists())
        self.assertFalse((self.repo / "b.txt").exists())

        result = review.decide("s", "c", "merge", node["run_id"], "approve", "")
        self.assertEqual(result["status"], "done")
        self.assertEqual((self.repo / "a.txt").read_text(encoding="utf-8"), "A")
        self.assertEqual((self.repo / "b.txt").read_text(encoding="utf-8"), "B")
        self.assertCountEqual(
            self.git("status", "--porcelain").splitlines(), ["?? a.txt", "?? b.txt"]
        )

    def test_failed_verification_does_not_write_back(self):
        self.parents()
        node = self.integration("test -f a.txt && test -f b.txt && test -f missing.txt")
        self.assertEqual(node["status"], "failed")
        self.assertEqual(node["verification"], "failed")
        self.assertFalse((self.repo / "a.txt").exists())
        self.assertFalse((self.repo / "b.txt").exists())
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_same_file_from_two_parents_conflicts(self):
        self.parents("same.txt", "same.txt")
        node = self.integration("test -f same.txt")
        self.assertEqual(node["status"], "failed")
        self.assertIn("冲突", node["reason"])
        self.assertFalse((self.repo / "same.txt").exists())
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_source_change_before_approval_rejects_apply(self):
        self.parents()
        node = self.integration()
        self.assertEqual(node["status"], "review", node.get("reason"))
        (self.repo / "README.md").write_text("user edit\n", encoding="utf-8")

        with self.assertRaises(ValueError):
            review.decide("s", "c", "merge", node["run_id"], "approve", "")
        self.assertEqual((self.repo / "README.md").read_text(encoding="utf-8"), "user edit\n")
        self.assertFalse((self.repo / "a.txt").exists())
        self.assertFalse((self.repo / "b.txt").exists())

    def test_rerunning_parent_invalidates_approval(self):
        self.parents()
        node = self.integration()
        rerun = runner.rerun_node("s", "c", "a", blocking=True)
        self.assertEqual(rerun["status"], "done")
        self.assertNotEqual(rerun["run_id"], node["input_runs"]["a"])
        with self.assertRaisesRegex(ValueError, "上游"):
            review.decide("s", "c", "merge", node["run_id"], "approve")
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_changed_patch_blocks_preview_and_write(self):
        self.parents()
        node = self.integration()
        patch = Path(node["workspace"]["path"]).parent / "changes.patch"
        patch.write_bytes(patch.read_bytes() + b"extra")
        with self.assertRaisesRegex(ValueError, "补丁"):
            review.preview("s", "c", "merge", node["run_id"])
        with self.assertRaisesRegex(ValueError, "补丁"):
            review.decide("s", "c", "merge", node["run_id"], "approve")
        self.assertEqual(self.git("status", "--porcelain"), "")
        review.decide("s", "c", "merge", node["run_id"], "reject", "内容变化")

    def test_switched_branch_at_same_commit_blocks_write(self):
        self.parents()
        node = self.integration()
        self.git("checkout", "-qb", "other-test-branch")
        with self.assertRaisesRegex(ValueError, "分支"):
            review.decide("s", "c", "merge", node["run_id"], "approve")
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_undeclared_changes_fail(self):
        node = runner.run_node(
            session_id="s", canvas_id="c", node_id="a", cwd=str(self.repo),
            cli="shell", label="a", prompt="echo A > a.txt && echo B > other",
            workspace_mode="isolated", artifacts=["a.txt"])
        self.assertEqual(node["status"], "failed")
        self.assertIn("未声明", node["reason"])
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_verification_must_not_rewrite_outputs(self):
        self.parents()
        node = self.integration("echo changed > a.txt")
        self.assertEqual(node["status"], "failed")
        self.assertIn("复验命令改变", node["reason"])
        self.assertEqual(self.git("status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()

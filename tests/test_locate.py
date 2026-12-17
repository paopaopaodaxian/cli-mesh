import tempfile
import unittest
from pathlib import Path

from core import locate


class LocateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.cwd = self.base / "cwd"
        self.cwd.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, relative):
        path = self.cwd / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("content", encoding="utf-8")
        return path

    def test_finds_chinese_filename(self):
        declaration = "缺失/配置/设置.txt"
        self._write("src/配置/设置.txt")

        results, truncated = locate.find(str(self.cwd), [declaration])

        self.assertEqual(results, {declaration: ["src/配置/设置.txt"]})
        self.assertFalse(truncated)

    def test_returns_multiple_candidates_as_sorted_posix_paths(self):
        declaration = "old/target.py"
        candidates = ["z/target.py", "a/target.py", "nested/deep/target.py"]
        for candidate in candidates:
            self._write(candidate)

        results, truncated = locate.find(str(self.cwd), [declaration])

        self.assertEqual(results, {declaration: sorted(candidates)})
        self.assertFalse(truncated)

    def test_returns_no_candidates_for_missing_name(self):
        declaration = "lib/absent.py"
        self._write("lib/present.py")

        results, truncated = locate.find(str(self.cwd), [declaration])

        self.assertEqual(results, {declaration: []})
        self.assertFalse(truncated)

    def test_skips_hidden_node_modules_symlinks_and_directories(self):
        declaration = "missing/target.txt"
        self._write("visible/target.txt")
        self._write(".hidden/target.txt")
        self._write("src/.hidden/target.txt")
        self._write("node_modules/target.txt")
        self._write("src/node_modules/target.txt")
        (self.cwd / "directory" / "target.txt").mkdir(parents=True)

        outside = self.base / "outside"
        outside.mkdir()
        outside_file = outside / "target.txt"
        outside_file.write_text("outside", encoding="utf-8")
        (self.cwd / "target.txt").symlink_to(outside_file)
        (self.cwd / "linked-directory").symlink_to(
            outside, target_is_directory=True
        )

        results, truncated = locate.find(str(self.cwd), [declaration])

        self.assertEqual(results, {declaration: ["visible/target.txt"]})
        self.assertFalse(truncated)

    def test_rejects_absolute_and_parent_relative_paths(self):
        self._write("src/escape.txt")
        (self.base / "escape.txt").write_text("outside", encoding="utf-8")
        declarations = [
            str(self.cwd / "src" / "escape.txt"),
            "../escape.txt",
            "safe/../escape.txt",
        ]

        results, truncated = locate.find(str(self.cwd), declarations)

        for declaration in declarations:
            with self.subTest(declaration=declaration):
                self.assertEqual(results.get(declaration, []), [])
        self.assertFalse(truncated)

    def test_max_per_file_truncates_candidates(self):
        declaration = "missing/duplicate.txt"
        candidates = ["a/duplicate.txt", "b/duplicate.txt", "c/duplicate.txt"]
        for candidate in candidates:
            self._write(candidate)

        results, truncated = locate.find(
            str(self.cwd), [declaration], max_per_file=2
        )

        paths = results[declaration]
        self.assertEqual(len(paths), 2)
        self.assertEqual(paths, sorted(paths))
        self.assertTrue(set(paths).issubset(candidates))
        self.assertTrue(truncated)

    def test_max_entries_truncates_scan(self):
        declarations = [f"missing/entry_{index}.txt" for index in range(6)]
        for index in range(6):
            self._write(f"entry_{index}.txt")

        results, truncated = locate.find(
            str(self.cwd), declarations, max_entries=2, max_per_file=8
        )

        self.assertLess(sum(len(paths) for paths in results.values()), 6)
        self.assertTrue(truncated)


if __name__ == "__main__":
    unittest.main()

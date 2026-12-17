import unittest

from core.issues import summarize


def make_canvas(canvas_id, updated_at, *nodes):
    return dict(canvas_id=canvas_id, updated_at=updated_at, nodes=list(nodes))


def make_node(status, resolved=False):
    node = dict(status=status)
    if resolved:
        node["resolution"] = {"resolved": True}
    return node


class IssueSummaryTests(unittest.TestCase):
    def test_latest_done_keeps_old_failures_and_blocks_in_history(self):
        result = summarize([
            make_canvas("new", "2026-01-02T00:00:00Z", make_node("done")),
            make_canvas("old", "2026-01-01T00:00:00Z",
                        make_node("failed"), make_node("blocked")),
        ])
        self.assertEqual(result["current_canvas_id"], "new")
        self.assertEqual(result["status"], "done")
        self.assertEqual(result["history_open"], 2)
        self.assertEqual(result["current_open"], 0)

    def test_resolved_old_node_reduces_history_open(self):
        result = summarize([
            make_canvas("old", "2026-01-01T00:00:00Z",
                        make_node("failed", resolved=True), make_node("blocked")),
            make_canvas("new", "2026-01-02T00:00:00Z", make_node("done")),
        ])
        self.assertEqual(result["history_open"], 1)
        self.assertEqual(result["resolved_nodes"], 1)

    def test_current_failed_and_blocked_statuses(self):
        for status in ("failed", "blocked"):
            with self.subTest(status=status):
                result = summarize([make_canvas(
                    "current", "2026-01-01T00:00:00Z", make_node(status)
                )])
                self.assertEqual(result["status"], status)
                self.assertEqual(result["current_open"], 1)

    def test_running_takes_priority_over_failed(self):
        result = summarize([make_canvas(
            "current", "2026-01-01T00:00:00Z",
            make_node("failed"), make_node("running"),
        )])
        self.assertEqual(result["status"], "running")

    def test_empty_is_idle(self):
        result = summarize([])
        self.assertEqual(result["status"], "idle")
        self.assertIsNone(result["current_canvas_id"])
        self.assertEqual(result["history_open"], 0)
        self.assertEqual(result["current_open"], 0)
        self.assertEqual(result["resolved_nodes"], 0)


if __name__ == "__main__":
    unittest.main()

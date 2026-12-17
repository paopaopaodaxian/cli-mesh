import json
import unittest

from core import rollup


SESSION_KEYS = {"cli", "id", "lane", "turn", "reuses", "runs",
                "actual_tokens", "estimated_tokens", "cached_tokens",
                "input_tokens", "output_tokens", "unmeasured"}


def usage(source, total, input_tokens=0, output_tokens=0, cached_tokens=0, model="m"):
    return dict(source=source, model=model, total_tokens=total,
                input_tokens=input_tokens, output_tokens=output_tokens,
                cached_tokens=cached_tokens)


def meta(canvas, node, run_id, cli, session_key=None, session=None,
         usage_value=None, **extra):
    item = dict(canvas_id=canvas, node_id=node, run_id=run_id, cli=cli,
                label=node, prompt="SECRET_PROMPT", cwd="/private/secret/path",
                usage=usage_value, **extra)
    if session_key is not None:
        item[session_key] = session
    return item


class SessionRollupTests(unittest.TestCase):
    def test_cross_canvas_multi_turn_dedup_and_actual_only_breakdown(self):
        sid = "session_cross"
        first = meta("c1", "n1", "r1", "kimi", "kimi_session",
                     dict(id=sid, mode="new", lane="main", turn=1),
                     usage("actual", 28, 20, 8, 5))
        second = meta("c2", "n2", "r2", "kimi", "kimi_session",
                      dict(id=sid, mode="reused", lane="main", turn=2),
                      usage("actual", 12, 10, 2, 3))
        third = meta("c2", "n3", "r3", "kimi", "kimi_session",
                     dict(id=sid, mode="reused", lane="main", turn=3),
                     usage("estimated", 10, 7, 3, 4))
        fourth = meta("c3", "n4", "r4", "kimi", "kimi_session",
                      dict(id=sid, mode="reused", lane="main", turn=4))
        duplicate = dict(first, usage=usage("actual", 999, 999, 999, 999))
        result = rollup.aggregate("Codex", [first, second, first, duplicate, third, fourth])

        self.assertEqual(len(result["sessions"]), 1)
        session = result["sessions"][0]
        self.assertEqual(set(session), SESSION_KEYS)
        self.assertEqual(session, {
            "cli": "kimi", "id": sid, "lane": "main", "turn": 4,
            "reuses": 3, "runs": 4, "actual_tokens": 40,
            "estimated_tokens": 10, "cached_tokens": 8,
            "input_tokens": 30, "output_tokens": 10, "unmeasured": 1,
        })
        # Existing totals keep their original semantics (estimated cached stays there).
        self.assertEqual(result["runs"], 4)
        self.assertEqual(result["actual_tokens"], 40)
        self.assertEqual(result["estimated_tokens"], 10)
        self.assertEqual(result["cached_tokens"], 12)
        self.assertEqual(result["unmeasured"], 1)
        self.assertEqual(result["models"][0]["actual_tokens"], 40)
        self.assertEqual(len(result["tasks"]), 4)
        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("SECRET_PROMPT", serialized)
        self.assertNotIn("/private/secret/path", serialized)

    def test_deepseek_to_kimi_handoff_history_and_legacy_runs(self):
        ds = meta("c1", "ds", "d1", "deepseek", "deepseek_session",
                  dict(id="ds_sid", mode="new", lane="main", turn=1),
                  usage("actual", 15, 12, 3, 4))
        ds_next = meta("c2", "ds2", "d2", "deepseek", "deepseek_session",
                       dict(id="ds_sid", mode="reused", lane="main", turn=2),
                       usage("actual", 9, 8, 1, 2))
        kimi = meta("c1", "work", "k1", "kimi", "kimi_session",
                    dict(id="kimi_sid", mode="fresh", lane="", turn=1),
                    usage("actual", 20, 15, 5, 5))
        kimi_dup = dict(kimi, usage=usage("actual", 500, 500, 500, 500))
        # Historical Kimi recovery without session metadata remains in old totals.
        old_kimi = meta("c1", "old", "h1", "kimi", usage_value=usage("actual", 8, 6, 2, 1))
        # Legacy tasks with no session at all, plus ignored non-matching/blank IDs.
        old_tool = meta("c1", "tool", "h2", "codex", usage_value=usage("estimated", 4, 4, 0))
        mismatch = meta("c2", "mis", "d3", "kimi", "deepseek_session",
                        dict(id="wrong_sid", mode="new", lane="main", turn=1),
                        usage("actual", 2, 1, 1, 0))
        blank = meta("c2", "blank", "d4", "deepseek", "deepseek_session",
                     dict(id="  ", mode="new", lane="main", turn=1),
                     usage("actual", 3, 1, 2, 0))
        runs = [ds, ds_next, kimi, kimi_dup, old_kimi, old_tool, mismatch, blank]
        result = rollup.aggregate("Codex", runs)

        sessions = {(item["cli"], item["id"]): item for item in result["sessions"]}
        self.assertEqual(set(sessions), {("deepseek", "ds_sid"), ("kimi", "kimi_sid")})
        self.assertEqual(sessions[("deepseek", "ds_sid")], {
            "cli": "deepseek", "id": "ds_sid", "lane": "main", "turn": 2,
            "reuses": 1, "runs": 2, "actual_tokens": 24,
            "estimated_tokens": 0, "cached_tokens": 6,
            "input_tokens": 20, "output_tokens": 4, "unmeasured": 0,
        })
        self.assertEqual(sessions[("kimi", "kimi_sid")], {
            "cli": "kimi", "id": "kimi_sid", "lane": "", "turn": 1,
            "reuses": 0, "runs": 1, "actual_tokens": 20,
            "estimated_tokens": 0, "cached_tokens": 5,
            "input_tokens": 15, "output_tokens": 5, "unmeasured": 0,
        })
        # Dedup skips kimi_dup only; all old/no-session runs keep original totals.
        self.assertEqual(result["runs"], 7)
        self.assertEqual(result["actual_tokens"], 15 + 9 + 20 + 8 + 2 + 3)
        self.assertEqual(result["estimated_tokens"], 4)
        self.assertEqual(result["cached_tokens"], 4 + 2 + 5 + 1)
        self.assertEqual(result["unmeasured"], 0)
        for item in result["sessions"]:
            self.assertEqual(set(item), SESSION_KEYS)

    def test_missing_usage_counts_unmeasured_and_old_data_has_no_sessions(self):
        session = meta("c1", "n1", "r1", "deepseek", "deepseek_session",
                       dict(id="ds_only", mode="new", lane="work", turn=3), None)
        old = meta("c1", "n2", "r2", "kimi", usage_value=None)
        result = rollup.aggregate("Codex", [session, old])
        self.assertEqual(result["sessions"], [{
            "cli": "deepseek", "id": "ds_only", "lane": "work", "turn": 3,
            "reuses": 0, "runs": 1, "actual_tokens": 0,
            "estimated_tokens": 0, "cached_tokens": 0,
            "input_tokens": 0, "output_tokens": 0, "unmeasured": 1,
        }])
        self.assertEqual(result["runs"], 2)
        self.assertEqual(result["unmeasured"], 2)

        legacy = rollup.aggregate("Codex", [
            meta("c1", "a", "r1", "kimi", usage_value=usage("actual", 5, 4, 1, 2)),
            meta("c1", "b", "r2", "codex", usage_value=usage("estimated", 6, 6, 0)),
        ])
        self.assertEqual(legacy["sessions"], [])
        self.assertEqual((legacy["runs"], legacy["actual_tokens"],
                          legacy["estimated_tokens"], legacy["cached_tokens"]),
                         (2, 5, 6, 2))


if __name__ == "__main__":
    unittest.main()

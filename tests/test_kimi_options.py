import unittest
from core.kimi_sessions import validate


class Options(unittest.TestCase):
    def test_defaults(self):
        spec = {"cli": "kimi"}
        validate(spec)
        self.assertIsNone(spec["kimi_lane"])
        self.assertFalse(spec["kimi_fresh"])

    def test_invalid(self):
        for lane in ("../main", "", "a" * 49):
            with self.subTest(lane=lane):
                spec = {"cli": "kimi", "kimi_lane": lane}
                with self.assertRaises(ValueError):
                    validate(spec)

    def test_conflict(self):
        spec = {"cli": "kimi", "kimi_lane": "main", "kimi_fresh": True}
        with self.assertRaises(ValueError):
            validate(spec)

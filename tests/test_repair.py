import unittest

from dekimai.guard.repair import repair_json


class RepairTest(unittest.TestCase):
    def test_valid_json_is_left_alone(self):
        r = repair_json('{"a": 1}', ["fullwidth_quotes"])
        self.assertEqual(r.parsed, {"a": 1})
        self.assertEqual(r.applied, [])

    def test_fullwidth_quotes(self):
        # 暫定版で起きた壊れ方: 引用符が全角になる
        r = repair_json("{\u201ckind\u201d: \u201creply\u201d}", ["fullwidth_quotes"])
        self.assertEqual(r.parsed, {"kind": "reply"})
        self.assertEqual(r.applied, ["fullwidth_quotes"])

    def test_prose_and_fence_and_trailing_comma(self):
        text = '返事です。\n```json\n{"answer": "日曜日です", "evidence": ["promise-0003",],}\n```\nどうぞ'
        r = repair_json(text, ["fullwidth_quotes", "strip_prose", "trailing_comma"])
        self.assertEqual(r.parsed, {"answer": "日曜日です", "evidence": ["promise-0003"]})
        self.assertEqual(r.applied, ["strip_prose", "trailing_comma"])

    def test_check_names_are_skipped(self):
        r = repair_json('{"a": 1,}', ["name_dictionary", "trailing_comma"])
        self.assertEqual(r.parsed, {"a": 1})

    def test_gives_up(self):
        r = repair_json("まったく JSON ではない", ["fullwidth_quotes", "trailing_comma"])
        self.assertIsNone(r.parsed)
        self.assertIsNotNone(r.error)


if __name__ == "__main__":
    unittest.main()

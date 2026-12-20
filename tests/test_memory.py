import tempfile
import unittest
from pathlib import Path

from dekimai.memory import (
    RESIDENT_MAX_LINES,
    MemoryStore,
    Tier,
    is_duplicate,
    parse_memo,
    select_memo,
    select_memo_lines,
)
from dekimai.schema import MemoProposal

MEMO = """[!] わたしの名前はデキマイ。
事実: 近所の図書館は月曜が休み
約束: ソウタさんと映画を見る（いつ: 2027-01-10）
[~] 今週は返事を短めにする
事実: カレーは金曜に作る
"""


class ParseTest(unittest.TestCase):
    def test_tiers_and_line_numbers(self):
        lines = parse_memo(MEMO)
        self.assertEqual([x.tier for x in lines], [Tier.RESIDENT, Tier.NORMAL, Tier.NORMAL, Tier.TEMPORARY, Tier.NORMAL])
        self.assertEqual(lines[0].text, "わたしの名前はデキマイ。")
        self.assertEqual(lines[2].id, "m3")


class SelectTest(unittest.TestCase):
    def test_resident_always_and_original_order(self):
        out = select_memo_lines(MEMO, "映画はいつ？", max_lines=3)
        self.assertEqual([x.line_no for x in out], [1, 3, 5])  # 常駐、関係、新しい普通の順に選び、元の並びで返す

    def test_temporary_comes_last(self):
        out = select_memo_lines(MEMO, "映画はいつ？", max_lines=4)
        self.assertNotIn(4, [x.line_no for x in out])
        out = select_memo_lines(MEMO, "映画はいつ？", max_lines=10)
        self.assertIn(4, [x.line_no for x in out])

    def test_resident_cap_drops_oldest(self):
        memo = "\n".join(f"[!] 芯 {i}" for i in range(RESIDENT_MAX_LINES + 3))
        out = select_memo_lines(memo, "", max_lines=50)
        self.assertEqual(len(out), RESIDENT_MAX_LINES)
        self.assertEqual(out[0].text, "芯 3")

    def test_resident_char_cap(self):
        memo = "[!] " + "あ" * 500 + "\n[!] " + "い" * 500
        out = select_memo_lines(memo, "", max_chars=5000)
        self.assertEqual([x.line_no for x in out], [2])

    def test_compatible_string_form(self):
        self.assertTrue(select_memo(MEMO, "図書館").startswith("[!] わたしの名前はデキマイ。"))


class DuplicateAndStoreTest(unittest.TestCase):
    def test_is_duplicate(self):
        self.assertTrue(is_duplicate(MEMO, "事実: 近所の図書館は月曜が休み。"))
        self.assertTrue(is_duplicate(MEMO, "[!] 事実: 近所の図書館は月曜が休み"))
        self.assertFalse(is_duplicate(MEMO, "事実: 近所の図書館は火曜が休み"))

    def test_propose(self):
        with tempfile.TemporaryDirectory() as d:
            store = MemoryStore(Path(d), name_dictionary=("テニス",))
            ok = store.propose(MemoProposal("promise", "テニスの練習", when="2027-01-09"))
            self.assertTrue(ok.saved)
            self.assertFalse(store.propose(MemoProposal("promise", "テニスの練習", when="2027-01-09")).saved)
            self.assertFalse(store.propose(MemoProposal("promise", "卓球")).saved)  # 日時が無い
            self.assertFalse(store.propose(MemoProposal("fact", "デニスは楽しい")).saved)  # 表記
            self.assertFalse(store.propose(MemoProposal("fact", "晴れ"), read_happened=True).saved)
            self.assertEqual(store.ids(), ["m1"])


if __name__ == "__main__":
    unittest.main()

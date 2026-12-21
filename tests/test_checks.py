import unittest

from dekimai.guard.checks import (
    check_directives,
    check_evidence,
    check_hanzi,
    check_length,
    check_names,
    check_promises_have_when,
)
from dekimai.schema import parse_reply


class DirectiveAndEvidenceTest(unittest.TestCase):
    def test_broken_memo_line_is_sent_back(self):
        reply = parse_reply('覚えました。\nMEMO: {"content": "図書館は月曜休み"}')
        self.assertEqual(check_directives(reply)[0].check, "directive_memo")

    def test_unknown_evidence_id(self):
        reply = parse_reply("日曜日です [m99]。")
        self.assertEqual(check_evidence(reply, ["m3"])[0].check, "evidence")
        self.assertEqual(check_evidence(parse_reply("日曜日です [m3]。"), ["m3"]), [])

    def test_promise_needs_when(self):
        reply = parse_reply('MEMO: {"kind": "promise", "content": "卓球"}')
        self.assertEqual(check_promises_have_when(reply)[0].check, "memo_when")

    def test_length(self):
        self.assertTrue(check_length(parse_reply("あ" * 401)))


class NotationTest(unittest.TestCase):
    def test_one_char_typo(self):
        # 暫定版で「テニス」が「デニス」になった
        problems = check_names("土曜はデニスの練習です", ["テニス"])
        self.assertEqual(len(problems), 1)
        self.assertIn("デニス", problems[0].message)

    def test_correct_name(self):
        self.assertEqual(check_names("土曜はテニスの練習です", ["テニス"]), [])

    def test_names_inside_longer_word_are_not_errors(self):
        # 「テキスト」の「テキス」は「テニス」の 1 文字違いだが、長い語の一部なので誤記ではない
        self.assertEqual(check_names("ページのテキストを読みます", ["テニス"]), [])
        self.assertEqual(check_names("Museum に行く", ["Muse"]), [])
        self.assertEqual(check_names("Mise から聞いた", ["Muse"])[0].check, "name_dictionary")
        self.assertEqual(len(check_names("テキス、です", ["テニス"])), 1)
        # 道具の名前 ask_muse の muse は Muse の誤記ではない
        self.assertEqual(check_names("[ask_muse] で兄に聞きます", ["Muse"]), [])

    def test_simplified_hanzi(self):
        # 暫定版のメモに「之约」が混ざった
        self.assertEqual(check_hanzi("テニス之约")[0].check, "hanzi_check")
        self.assertEqual(check_hanzi("テニスの約束"), [])


if __name__ == "__main__":
    unittest.main()

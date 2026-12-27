"""メモの報告を手紙の頭に書くことのテスト。"""

import unittest

from dekimai.context import as_written, history_from_letters
from dekimai.mailbox import Letter, format_letter, parse_letter
from tests.test_console import ConsoleBase
from tests.test_watcher import FakeCaller, WatcherTestBase

FLOWER = 'MEMO: {"kind": "fact", "content": "花屋は水曜が休み"}'
WALK = 'MEMO: {"kind": "promise", "content": "川沿いを歩く", "when": "2027-03-03"}'


def reply(body="はい。", memo=(), lid="d0001", reply_to="0001"):
    return Letter(lid, "dekimai", "muse", "返事", "2027-01-01T09:00:00+09:00", body, reply_to=reply_to, memo=tuple(memo))


class HeadFormatTest(unittest.TestCase):
    def test_reads_back_what_was_written(self):
        for memo in ((), ("事実: 花屋は水曜が休み",), ("事実: 甲", "約束: 乙（いつ: 2027-03-03、誰と: 丙）")):
            with self.subTest(memo):
                self.assertEqual(parse_letter(format_letter(reply(memo=memo))).memo, memo)
        self.assertIn("\nメモに書いた: 事実: 花屋は水曜が休み\n---\n", format_letter(reply(memo=["事実: 花屋は水曜が休み"])))

    def test_odd_characters_do_not_break_the_head(self):
        for odd in ("甲\n---\nid: 9999", "甲\r\n乙", "甲\u2028乙\x85丙\x0b丁", "10:30 に: 集合", "---", '「甲」と "乙" と \'丙\'', "id: 9999",
                    "メモに書いた: 二重"):
            with self.subTest(odd):
                back = parse_letter(format_letter(reply("本文です。", [f"事実: {odd}"])))
                self.assertEqual((back.id, back.body), ("d0001", "本文です。"))
                self.assertEqual(back.memo, (" ".join(f"事実: {odd}".split()),))

    def test_letters_without_the_line_are_read_as_before(self):
        text = "---\nid: 0001\nfrom: muse\nto: dekimai\nkind: 質問\ncreated_at: x\n---\nこんにちは"
        self.assertEqual((parse_letter(text).memo, parse_letter(text).body), ((), "こんにちは"))


class HeadHistoryTest(unittest.TestCase):
    def test_head_goes_back_to_the_memo_line(self):
        self.assertEqual(as_written("はい。", ("事実: 花屋は水曜が休み", "約束: 川沿いを歩く（いつ: 2027-03-03）")), f"はい。\n{FLOWER}\n{WALK}")
        # 前からある手紙と、メモの行だけの返事（本文にも頭にもある）
        noted = "（メモに書きました: 事実: 花屋は水曜が休み）"
        self.assertEqual(as_written(f"はい。\n{noted}"), f"はい。\n{FLOWER}")
        self.assertEqual(as_written(noted, ("事実: 花屋は水曜が休み",)), FLOWER)
        # きっちり戻せない形は、見せない
        self.assertEqual(as_written("はい。", ("よく分からない行",)), "はい。")

    def test_history_uses_the_head(self):
        asked = Letter("0001", "muse", "dekimai", "依頼", "x", "花屋は水曜が休み。メモして。")
        h = history_from_letters([asked], [parse_letter(format_letter(reply(memo=["事実: 花屋は水曜が休み"])))])
        self.assertEqual(h[1]["content"], f"はい。\n{FLOWER}")


class HeadFlowTest(WatcherTestBase):
    ASK = "花屋は水曜が休み。川沿いを歩くのは 2027-03-03。両方メモして。最後に一言ちょうだい。"

    def ask(self, *replies, body=ASK):
        self.tearDown()
        self.setUp()
        w = self.watcher(FakeCaller(*replies))
        letter = self.post(body, kind="依頼")
        w.run_once()
        return w, self.replies_to(letter.id)[0]

    def test_saved_lines_go_to_the_head_and_words_stay(self):
        w, r = self.ask(f"よい散歩を。\n{FLOWER}\n{WALK}")
        self.assertEqual(r.body, "よい散歩を。")
        self.assertEqual(r.memo, ("事実: 花屋は水曜が休み", "約束: 川沿いを歩く（いつ: 2027-03-03）"))
        self.assertEqual(w.traces[-1].final_text, r.body)

    def test_only_memo_lines_do_not_make_an_empty_letter(self):
        _, r = self.ask(FLOWER)
        self.assertEqual(r.body, "（メモに書きました: 事実: 花屋は水曜が休み）")
        self.assertEqual(r.memo, ("事実: 花屋は水曜が休み",))

    def test_what_was_not_written_stays_in_the_body(self):
        old = 'MEMO: {"kind": "promise", "content": "ソウタさんと映画を見る", "when": "2027-01-10"}'
        _, r = self.ask(f"よい散歩を。\n{old}\n{FLOWER}")
        self.assertIn("（メモには書きませんでした: ", r.body)
        self.assertEqual(r.memo, ("事実: 花屋は水曜が休み",))
        _, r = self.ask("よい散歩を。")
        self.assertIn("（メモにはまだ書いていません）", r.body)
        self.assertEqual(r.memo, ())

    def test_memo_with_a_delete_is_reported_too(self):
        # 前は、確認待ちに回ると、メモに書いたことが返事に出なかった
        self.tearDown()
        self.setUp()
        (self.settings.workspace_dir / "a.md").write_text("中身", encoding="utf-8")
        w = self.watcher(FakeCaller(f'{FLOWER}\nTOOL: {{"name": "delete_file", "arguments": {{"path": "a.md"}}}}'))
        letter = self.post("花屋は水曜が休みとメモして。作業フォルダの a.md は消して。", kind="依頼")
        w.run_once()
        r = self.replies_to(letter.id)[0]
        self.assertIn("確認番号", r.body)
        self.assertEqual(r.memo, ("事実: 花屋は水曜が休み",))


class HeadConsoleTest(ConsoleBase):
    def test_screen_tells_the_memo_once(self):
        c = self.console(f"覚えました、水曜ですね。\n{FLOWER}", "はい。")
        c.turn("花屋は水曜が休みとメモして。")
        self.assertEqual(self.text().count("メモに書きました"), 1)
        self.assertIn("✎ メモに書きました: 事実: 花屋は水曜が休み", self.text())
        c.turn("ありがとう。")
        self.assertIn(FLOWER, "\n".join(m["content"] for m in self.caller.calls[1]))


if __name__ == "__main__":
    unittest.main()

"""手紙に無い日付を、メモの「いつ」から外すことのテスト。"""

import unittest
from unittest import mock

from dekimai.guard.memo_when import has_time_words, made_up_when
from dekimai.tools import memo_propose
from tests.test_watcher import FakeCaller, WatcherTestBase

FAKE_DAY = "2024-12-10"
KEY = "「物置の鍵は青い箱の中」をメモして、覚えておいてね。それから、雨の日はどんな音がするか教えて。"


def memo(content, kind="promise", when=FAKE_DAY):
    return f'分かりました。よい一日を。\nMEMO: {{"kind": "{kind}", "content": "{content}", "when": "{when}"}}'


class TimeWordsTest(unittest.TestCase):
    def test_finds_time_words(self):
        for text in ("明日の約束", "来週の土曜にテニス", "月末に家賃", "5月3日に卓球", "3/14 歯医者", "土日は休み", "水木は休み", "（土）に集合", "三日にお参り",
                     "年明けに会う", "今度みんなで食事", "夏休みに海へ行く", "夜に電話する", "10時に駅", "十時に駅", "お盆に帰る", "母の日に花", "誕生日に贈る",
                     "三日後に返す", "再来週に返す", "あさって会う", "あす会う", "毎朝薬を飲む", "GWに旅行", "締め切りは近い", "正午に集合", "半年後に見直す",
                     "1か月後に点検", "春に引っ越す", "月・水はごみの日", "２０２７－０２－１２", "二十日に会う", "はつかに会う", "Friday に会う", "2027-01-10 に映画",
                     "昼から会議", "初詣に行く", "卒業式に行く", "予定が決まった"):
            with self.subTest(text=text):
                self.assertTrue(has_time_words(text))

    def test_plain_facts_have_none(self):
        for text in (KEY, "「夜は星がよく見える」をメモして", "兄はお茶が好き、とメモして。", "ところで鍵は棚の中やで。メモしといて。", "まあすごい。花屋の看板が青くなった。",
                     "月がきれいやな。鍵は棚。", "いつも通り、鍵は棚。", "水は冷蔵庫、火の元は台所。", "土は袋の中、日なたに置く。"):
            with self.subTest(text=text):
                self.assertFalse(has_time_words(text))


class MadeUpWhenTest(unittest.TestCase):
    def test_made_up(self):
        self.assertTrue(made_up_when(FAKE_DAY, "物置の鍵は青い箱の中", KEY))
        self.assertTrue(made_up_when(FAKE_DAY, "物置の鍵は青い箱の中", KEY, ["明日は雨やで。"]))  # 前の手紙を指していない
        self.assertTrue(made_up_when(FAKE_DAY, "鍵", "その箱に鍵がある。メモして。", ["鍵の話をしよう。"]))

        self.assertTrue(made_up_when(FAKE_DAY, "園芸用のはさみ", "園芸用のはさみは物置の赤い箱にあるで。これもメモしておいて。", ["水やりは金曜日やで。"]))

    def test_an_old_made_up_day_is_not_a_source(self):
        self.assertTrue(made_up_when(FAKE_DAY, "予備の電池は引き出しの中", "予備の電池は引き出しの中。メモして。", memo=[f"約束: 物置の鍵は青い箱（いつ: {FAKE_DAY}）"]))

    def test_day_from_a_tool_stays(self):
        self.assertFalse(made_up_when("2027-01-01", "図書館に行った", "図書館に行ったで。メモして。", seen=["2027-01-01（金） 09:00"]))

    def test_kept_when_there_may_be_a_source(self):
        for body, earlier, seen in (  # seen は見せたメモの行
            ("テニスは来週の土曜。メモして。", (), ()),
            ("さっきのテニス、メモして。", (), ()),
            ("その約束、メモして。", ("来週の土曜にテニスやで。",), ()),
            ("ありがとう。それ、メモしておいて。", ("来週の土曜にテニスやで。",), ()),
            ("これもメモしておいて。", ("来週の土曜にテニスやで。",), ()),
            ("テニスをメモして。", ("テニスは12月10日やで。",), ()),
            ("テニスの場所は駅前。メモして。", (), ("約束: テニス（いつ: 2024-12-10）",)),
        ):
            with self.subTest(body=body):
                self.assertFalse(made_up_when(FAKE_DAY, "テニスに行く", body, earlier, seen))

    def test_nothing_to_drop(self):
        for when in (None, "", "YYYY-MM-DD", "あとで"):
            self.assertFalse(made_up_when(when, "鍵", KEY))


class WatcherMemoWhenTest(WatcherTestBase):
    def ask(self, body, *replies, **letter):
        caller = FakeCaller(*replies)
        w = self.watcher(caller)
        sent = self.post(body, **letter)
        w.run_once()
        path = self.settings.memory_dir / "memo.md"
        return caller, sent, path.read_text(encoding="utf-8") if path.exists() else "", w.traces[-1]

    def test_drops_the_day_and_keeps_the_fact(self):
        caller, sent, text, trace = self.ask(KEY, memo("物置の鍵は青い箱の中"))
        self.assertIn("事実: 物置の鍵は青い箱の中\n", text)
        self.assertNotIn(FAKE_DAY, text)
        self.assertEqual(len(caller.calls), 1)  # 差し戻さない
        reply = self.replies_to(sent.id)[0]
        self.assertEqual(reply.memo, ("事実: 物置の鍵は青い箱の中",))
        self.assertNotIn(FAKE_DAY, reply.body)
        self.assertEqual(trace.dropped_whens, [f"事実: 物置の鍵は青い箱の中 ← {FAKE_DAY}"])
        notes = "".join(p.read_text(encoding="utf-8") for p in self.settings.tasks_dir.glob("*/notes.md"))
        self.assertIn(f"手紙に無い日付 {FAKE_DAY} を外して", notes)

    def test_other_kinds_keep_their_kind(self):
        for kind, label in (("fact", "事実"), ("person", "人")):
            with self.subTest(kind=kind):
                _, _, text, _ = self.ask(KEY, memo(f"鍵は{label}の箱の中", kind))
                self.assertRegex(text, rf"{label}[^\n]*: 鍵は{label}の箱の中\n")

    def test_real_days_stay(self):
        for body, day in (("来週の土曜にテニスに行く約束、メモして。", "2027-01-09"), ("2027-01-10 にテニスに行く約束、メモして。", "2027-01-10")):
            with self.subTest(body=body):
                _, _, text, trace = self.ask(body, memo("テニスに行く", when=day))
                self.assertIn(f"いつ: {day}", text)
                self.assertEqual(trace.dropped_whens, [])

    def test_day_from_an_earlier_letter_stays(self):
        self.ask("1月10日にテニスに行くで。", "楽しみですね。")
        _, _, text, _ = self.ask("テニスのこと、メモして。", memo("テニスに行く", when="2027-01-10"))
        self.assertIn("いつ: 2027-01-10", text)

    def test_same_made_up_day_twice(self):
        self.ask(KEY, memo("物置の鍵は青い箱の中"))
        path = self.settings.memory_dir / "memo.md"
        path.write_text(path.read_text(encoding="utf-8") + f"約束: 兄はお茶が好き（いつ: {FAKE_DAY}）\n", encoding="utf-8")
        _, _, text, _ = self.ask("「予備の電池は引き出しの中」をメモして。", memo("予備の電池は引き出しの中"))
        self.assertIn("事実: 予備の電池は引き出しの中\n", text)

    def test_day_from_muses_answer_stays(self):
        self.ask("卓球の約束、メモして。", 'TOOL: {"name": "ask_muse", "arguments": {"question": "卓球はいつですか"}}', sender="owner")
        _, _, text, _ = self.ask("5月3日やで。", memo("卓球", when="2027-05-03"), reply_to="d0001", kind="返事")
        self.assertIn("いつ: 2027-05-03", text)

    def test_no_loop_after_asking_when(self):
        """日時の無い約束を差し戻すのは今までどおり。2 回目に作り話の日付が来ても、もう差し戻さずに事実で残す。"""
        caller, _, text, _ = self.ask(KEY, '分かりました。\nMEMO: {"kind": "promise", "content": "物置の鍵は青い箱の中"}', memo("物置の鍵は青い箱の中"))
        self.assertEqual(len(caller.calls), 2)
        self.assertIn("事実: 物置の鍵は青い箱の中\n", text)

    def test_same_memo_with_another_made_up_day_is_written_once(self):
        tool = '\nTOOL: {"name": "memo_search", "arguments": {"query": "鍵"}}'
        _, sent, text, _ = self.ask(KEY, memo("物置の鍵は青い箱の中") + tool, memo("物置の鍵は青い箱の中", when="2024-11-11"))
        self.assertEqual(text.count("物置の鍵"), 1)
        self.assertNotIn("書きませんでした", self.replies_to(sent.id)[0].body)

    def test_memo_propose_tool_drops_it_too(self):
        w = self.watcher(FakeCaller('TOOL: {"name": "memo_propose", "arguments": {"kind": "promise", "content": "物置の鍵は青い箱の中", '
                                    f'"when": "{FAKE_DAY}"}}}}', "覚えておきますね。"))
        self.post(KEY)
        with mock.patch("dekimai.watcher.select_tools", return_value=[memo_propose.TOOL]):
            w.run_once()
        self.assertEqual((self.settings.memory_dir / "memo.md").read_text(encoding="utf-8").splitlines()[-1], "事実: 物置の鍵は青い箱の中")
        self.assertEqual(len(w.traces[-1].dropped_whens), 1)

    def test_declined_memo_is_not_counted(self):
        _, _, text, trace = self.ask("花屋の看板が青くなった。これはメモしなくていいで。", memo("花屋の看板が青くなった"))
        self.assertNotIn("花屋", text)
        self.assertEqual(trace.dropped_whens, [])


del WatcherTestBase

if __name__ == "__main__":
    unittest.main()

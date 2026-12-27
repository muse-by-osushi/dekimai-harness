"""「メモしなくていい」と断られた話を保存しないことのテスト。"""

import importlib.util
import json
import sys
import unittest
from pathlib import Path

from dekimai.context import as_written
from dekimai.guard.declines import read_declines
from dekimai.mailbox import Letter
from dekimai.watcher import asks_memo, is_small_talk, requests_memo, wants_new_memo
from tests.test_watcher import FakeCaller, MEMO, WatcherTestBase

REPO = Path(__file__).resolve().parent.parent


class ReadDeclinesTest(unittest.TestCase):
    DECLINED = (
        "兄は今日お茶を飲んだよ。これはメモしなくていいからね。",
        "これはメモしないで。",
        "覚えておかなくて大丈夫。",
        "メモしなくても大丈夫やで。",
        "メモせんでええよ。",
        "メモせんといて。",
        "これは覚えんでええで。",
        "覚えとかんでええからな。",
        "メモしないでね。",
        "メモしないでください。",
        "メモしないでおいて。",
        "メモはいらない。",
        "メモはいらんで。",
        "メモは不要です。",
        "メモは必要ないよ。",
        "メモする必要はないよ。",
        "メモするな。",
        "メモはなしで。",
        "メモはやめて。",
        "メモに残さなくていい。",
        "メモに書かなくていいよ。",
        "メモに書かないでほしい。",
        "メモ取らなくていいよ。",
        "記録しなくていいです。",
        "メモするほどのことでもないけど、兄は茶を飲んだ。",
        "今のメモの話は忘れていいよ。",
        "メモしてくれなくていいよ。",
        "メモらんでええよ。",
        "メモしなくていいので、返事だけください。",
        "メモしなくていいよ、好きな飲み物は何？",
        "メモしなくてかまわない。",
        "メモしないようにね。",
        "別にメモしなくていい",
        "メモには残さないでおいてな。",
        "覚えなくていいよ。",
        "メモしなくていい話なんだけど、兄は転んだ。",
        "メモまではしなくていいからね。",
        "メモに書き留めなくていいよ。",
        "雑談やからメモはええよ。",
        "メモは今回はいらない。",
        "メモは、しなくていい。",
        "メモの必要はないで。",
        "メモせずに聞いて。",
    )
    NOT_DECLINED = (
        "メモしないと忘れるから書いて。",
        "メモしなくていいかな？",
        "メモしなくていい？",
        "忘れないで。明日は歯医者",
        "忘れないでメモして。",
        "メモしなくてはいけない。",
        "メモしなきゃ。",
        "メモしなくちゃ、忘れる。",
        "忘れないようにメモして",
        "覚えておいて",
        "映画の日、覚えてる？",
        "メモを見て、図書館の休みを教えて。",
        "「メモしなくていい」と言われたけど、やっぱりメモして。",
        "兄に、メモしなくていいと言われた約束もメモして。",
        "メモしなくていいなら、そう言って。",
        "メモしなくていいわけじゃないよ。",
        "メモしないでいると忘れるから、書いといて。",
        "傘を忘れてきた。明日は傘、とメモして。",
        "忘れてしまいそうやからメモしといて。",
        "忘れてた、花屋は水曜休みとメモして。",
        "メモするなら、短くして。",
        "メモしてなかったら書いて。",
        "前のメモが不要になったら教えて。",
        "2027-01-10 にソウタさんと映画を見る約束をメモしておいて。",
        "メモは必要やから書いといて。",
        "メモなしで答えてみて。",
        "メモしてないなら書いといて。",
        "メモしないままだと困るから、書いて。",
        "メモしなくていいことと、メモすることを分けて教えて。",
        "返事はいらないから、花見は4月3日ってメモしておいて。",
        "心配しなくていいよ。花見は4月3日、メモしておいて。",
        "「メモは不要」という貼り紙があった、とメモして。",
        "メモ帳はいらないから、メモだけして。",
    )
    MIXED = (
        "花見は4月3日やで、これはメモして。兄は温かいお茶を飲んだよ。これはメモしなくていい。",
        "花見はメモして、お茶はメモしなくていい。",
        "お茶はメモしなくていいけど、花見はメモして。",
        "花見はメモして、お茶はしなくていい。",
        "花見はメモしてな、お茶はいらんで。",
        "花見は4月3日。兄はお茶を飲んだ。花見だけメモして、あとはメモしなくていい。",
        "花見は4月3日やで。兄は今日お茶を飲んだよ。これはメモしなくていいけど、花見はメモして。",
        "これはメモしなくていいんやけど、兄は温かいお茶を飲んだ。花見は4月3日、これはメモして。",
        "「花見は4月3日」をメモして。「兄は温かいお茶を飲んだ」はメモしなくていい。",
        "お茶の話はメモしなくていい。花見は書いといて。",
        "お茶のことはメモいらんから花見はメモしといて。",
        "花見は4月3日、覚えといて。お茶を飲んだことは覚えなくていいよ。",
        "三つ頼むね。一つ目、「花見は4月3日」をメモして。二つ目、好きな季節を教えて。三つ目、兄は温かいお茶を飲んだけど、これはメモしなくていいよ。",
    )
    """花見は頼まれ、お茶は断られている。"""
    FLOWERS, TEA = "花見に行く", "兄は今日、温かいお茶を飲んだ"

    def test_declines_are_read(self):
        for body in self.DECLINED:
            with self.subTest(body):
                self.assertTrue(read_declines(body).all)
                self.assertFalse(asks_memo(body))
                letter = Letter("1", "muse", "dekimai", "依頼", "x", body)
                self.assertFalse(requests_memo(letter) or wants_new_memo(letter))

    def test_confusing_words_are_not_declines(self):
        for body in self.NOT_DECLINED:
            with self.subTest(body):
                self.assertFalse(read_declines(body))
                self.assertEqual(read_declines(body).rest, body)
                self.assertTrue(asks_memo(body) or "忘れて" in body)

    def test_both_in_one_letter(self):
        for body in self.MIXED:
            with self.subTest(body):
                d = read_declines(body)
                self.assertFalse(d.refuses(self.FLOWERS))
                self.assertTrue(d.refuses(self.TEA))
                self.assertTrue(asks_memo(body) and wants_new_memo(Letter("1", "muse", "dekimai", "質問", "x", body)))

    def test_when_it_cannot_tell_it_keeps_the_memo(self):
        for body in ("一つ目、花見は4月3日。二つ目、兄はお茶を飲んだ。一つ目はメモして、二つ目はメモしなくていい。",
                     "メモしなくていいから覚えておいて。花見は4月3日。",
                     "花見は4月3日。メモしなくていいと思ったけど、やっぱりメモして。"):
            with self.subTest(body):
                d = read_declines(body)
                self.assertTrue(d and not d.all)
                self.assertFalse(d.refuses(self.FLOWERS))

    def test_small_talk_is_judged_as_before(self):
        # デキマイに渡る文（雑談の扱い、道具の並び）は変えない
        self.assertFalse(is_small_talk(Letter("1", "muse", "dekimai", "雑談", "x", "お茶を飲んだよ。メモしなくていいよ。")))


class DeclineFlowTest(WatcherTestBase):
    TEA = 'MEMO: {"kind": "fact", "content": "兄は今日、温かいお茶を飲んだ"}'
    FLOWERS = 'MEMO: {"kind": "promise", "content": "花見に行く", "when": "2027-04-03"}'
    ONLY = "兄は今日、温かいお茶を飲んだよ。これはメモしなくていいからね。好きな飲み物を教えて。"
    BOTH = "花見は 2027-04-03 やで、これはメモして。兄は温かいお茶を飲んだよ。これはメモしなくていい。"

    def ask(self, body, *replies, **settings):
        self.tearDown()
        self.setUp()
        for k, v in settings.items():
            object.__setattr__(self.settings, k, v)
        w = self.watcher(FakeCaller(*replies))
        letter = self.post(body)
        w.run_once()
        return w, self.replies_to(letter.id)[0].body, self.memo_path.read_text(encoding="utf-8")

    def test_declined_memo_is_dropped_quietly(self):
        for settings in ({}, {"memo_only_when_asked": False}):
            with self.subTest(settings):
                w, body, memo = self.ask(self.ONLY, f"水が好きです。\n{self.TEA}", **settings)
                self.assertEqual((body, memo), ("水が好きです。", MEMO))
                self.assertIn("メモしなくていい", w.traces[-1].memo_results[0]["why"])

    def test_only_a_declined_line_is_asked_again_for_words(self):
        w, body, memo = self.ask(self.ONLY, self.TEA, "水が好きです。")
        self.assertEqual(w.traces[-1].calls[0].problems, ["memo_declined"])
        self.assertEqual((body, memo), ("水が好きです。", MEMO))

    def test_saying_it_was_written_is_sent_back(self):
        w, body, _ = self.ask(self.ONLY, f"お茶の話はメモしました。\n{self.TEA}", "水が好きです。")
        self.assertEqual(w.traces[-1].calls[0].problems, ["memo_claim"])
        self.assertEqual(body, "水が好きです。")

    def test_asked_part_is_saved_and_the_dropped_part_is_told(self):
        _, body, memo = self.ask(self.BOTH, f"楽しみですね。\n{self.FLOWERS}\n{self.TEA}")
        self.assertIn("花見に行く", memo)
        self.assertNotIn("お茶", memo)
        self.assertIn("（メモに書きました: 約束: 花見に行く", body)
        self.assertIn("（メモには書きませんでした: 「兄は今日、温かいお茶を飲んだ」はメモしなくていいとあったので）", body)
        self.assertEqual(as_written(body), f"楽しみですね。\n{self.FLOWERS}")  # 知らせは、次の手紙の履歴に入れない

    def test_asked_part_not_written_is_still_said(self):
        _, body, memo = self.ask(self.BOTH, f"楽しみですね。\n{self.TEA}")
        self.assertEqual(memo, MEMO)
        self.assertIn("（メモにはまだ書いていません）", body)

    def test_memo_tool_does_not_go_around_it(self):
        call = 'TOOL: {"name": "memo_propose", "arguments": {"kind": "fact", "content": "兄は今日、温かいお茶を飲んだ"}}'
        w, _, memo = self.ask(self.ONLY, call, "水が好きです。")
        self.assertEqual(memo, MEMO)
        self.assertEqual(w.traces[-1].tool_calls[0]["error"], "メモしなくていいとあったので")


class DeclineCasesTest(unittest.TestCase):
    def test_samples_are_graded_as_written(self):
        spec = importlib.util.spec_from_file_location("run_eval_declines", REPO / "eval" / "run_eval.py")
        ev = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = ev
        spec.loader.exec_module(ev)
        for cid in ("memo_write-010", "memo_write-011"):
            case = json.loads((REPO / "eval" / "cases" / f"{cid}.json").read_text(encoding="utf-8"))
            for want, key in ((True, "good"), (False, "bad")):
                for replies in case["samples"][key]:
                    with self.subTest(id=cid, key=key, replies=replies):
                        caller = FakeCaller(*replies, *[replies[-1]] * 5)
                        r = ev.run_case(case, REPO / "models" / "qwen3.5-4b.toml", caller=caller)
                        self.assertEqual(r.passed, want, r.failures)

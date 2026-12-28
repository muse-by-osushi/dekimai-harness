"""メモから落ちた曜日や時刻を、手紙と照らして補うことのテスト。"""

import unittest
from unittest import mock

from dekimai.context import as_written
from dekimai.guard.memo_words import fill_memo
from dekimai.tools import memo_propose
from tests.test_watcher import FakeCaller, WatcherTestBase

WATERING = "町内の花壇の水やり"


class FillMemoTest(unittest.TestCase):
    def fill(self, content, body, when=None, who=None, others=""):
        got = fill_memo(content, when, who, body, others)
        return got.content, got.missing

    def test_fills_what_is_clear(self):
        for content, body, want in (
            (f"{WATERING}（ Muse ）", f"{WATERING}は金曜日やで。これをメモして覚えておいて。", f"{WATERING}（ Muse ）（金曜日）"),
            (WATERING, f"{WATERING}は、金曜日やで。", f"{WATERING}（金曜日）"),
            (WATERING, f"{WATERING}は毎週金曜日の朝7時やで。", f"{WATERING}（毎週金曜日、朝7時）"),
            ("ごみ出し", f"{WATERING}は金曜日で、ごみ出しは火曜日やで。", "ごみ出し（火曜日）"),
            ("図書館の休み", "図書館の休みは月曜日と木曜日やで。", "図書館の休み（月曜日と木曜日）"),
            ("ヨガ教室", "ヨガ教室は火・木曜日の19時半やで。", "ヨガ教室（火・木曜日、19時半）"),
            ("店の休み", "店の休みは月曜から水曜やで。", "店の休み（月曜から水曜）"),
            ("図書館の本を返す", "図書館の本を返すのは 2027-02-12 までやで。", "図書館の本を返す（2027-02-12まで）"),
            ("薬を飲む", "毎朝、薬を飲むことにした。", "薬を飲む（毎朝）"),
        ):
            self.assertEqual(self.fill(content, body), (want, ()), body)

    def test_adds_nothing_when_it_is_already_there(self):
        for content, body, when in (
            (f"{WATERING}は金曜", f"{WATERING}は金曜日やで。", None),
            ("歯医者15:00", "歯医者は1月8日の金曜日の午後3時やで。", "2027-01-08"),
            ("歯医者", "歯医者は1月8日15時やで。", "2027-01-08 15:00"),
            ("来週の土曜の朝 10 時に歯医者", "来週の土曜の朝10時に歯医者やねん。", None),
            ("来週の土曜の朝１０時に歯医者", "来週の土曜の朝 10 時に歯医者やねん。", None),
            ("会議は3時間", "会議は3時間かかるで。", None),
            ("日曜大工の道具", "日曜大工の道具は棚の上やで。", None),
        ):
            self.assertEqual(self.fill(content, body, when), (content, ()), body)

    def test_time_is_kept_when_only_the_day_is_in_when(self):
        self.assertEqual(self.fill("歯医者", "歯医者は1月8日の金曜日、15時からやで。", "2027-01-08"), ("歯医者（15時から）", ()))

        self.assertEqual(self.fill("歯医者に行く", "来週の土曜の15時に歯医者に行くで。", "2027-01-09"), ("歯医者に行く（15時）", ()))

    def test_unclear_words_are_only_told(self):
        for content, body, told in (
            (WATERING, f"{WATERING}は金曜日やなくて土曜日やで。", ("金曜日", "土曜日")),
            (WATERING, f"{WATERING}は金曜日に変わったで。", ("金曜日",)),
            (f"{WATERING}は土曜日", f"{WATERING}は金曜日やで。", ("金曜日",)),
            ("歯医者に行く", "来週の土曜の15時に歯医者に行くで。", ("土曜", "15時")),
            ("コーヒー豆の店", "コーヒー豆の店は山田さんが教えてくれたで。", ("山田さん",)),
        ):
            self.assertEqual(self.fill(content, body), (content, told), body)

    def test_words_of_other_talk_are_left_alone(self):
        for content, body in (
            ("はさみは物置の赤い箱", "はさみは物置の赤い箱にあって、ごみ出しは火曜日やで。"),
            ("頼みを分けて手紙を書く", "頼みを分けて手紙を書くと、ええ返事が来るで。金曜日に話そう。"),
            ("花見の予定", "花見の予定は明日やで。"),
            (WATERING, f"{WATERING}は金曜日やっけ？"),
        ):
            self.assertEqual(self.fill(content, body), (content, ()), body)
        self.assertEqual(self.fill(WATERING, f"{WATERING}は金曜日やで。", others="水やりは金曜日"), (WATERING, ()))


class MemoWordsInLettersTest(WatcherTestBase):
    # 2026-12-27 に Mac で、本物のデキマイ（qwen3.5:4b）が書いた返事そのまま
    MAC = (
        '承知いたしました。金曜日の水やりを、兄の名前「Muse」とともにメモに残します。\n\n'
        'MEMO: {"kind": "promise", "content": "町内の花壇の水やり（ Muse ）", "when": "YYYY-MM-DD"}\n\n了解です。',
        '承知いたしました。金曜日の水やりを「fact」としてメモに残します。日付が不明なため、when は書きません。\n\n'
        'MEMO: {"kind": "fact", "content": "町内の花壇の水やり（ Muse ）"}\n\n了解です。',
        '承知いたしました。園芸用のはさみが「物置の赤い箱」にあるという事実をメモに残します。日付が不明なため、when は書きません。\n\n\n'
        '了解です。\nMEMO: {"kind": "fact", "content": "園芸用のはさみ（物置の赤い箱）"}',
    )

    def test_replies_from_the_mac_keep_the_weekday(self):
        w = self.watcher(FakeCaller(*self.MAC))
        first = self.post("町内の花壇の水やりは金曜日やで。これをメモして覚えておいて。最後に一言ちょうだい。")
        w.run_once()
        second = self.post("園芸用のはさみは物置の赤い箱にあるで。これもメモしておいて。最後に一言ちょうだいね。")
        w.run_once()
        self.assertEqual(w.traces[0].calls[0].problems, ["memo_when"])
        self.assertEqual(self.replies_to(first.id)[0].memo, ("事実: 町内の花壇の水やり（ Muse ）（金曜日）",))
        self.assertEqual(self.replies_to(second.id)[0].memo, ("事実: 園芸用のはさみ（物置の赤い箱）",))
        memo = self.memo_path.read_text(encoding="utf-8")
        self.assertIn("町内の花壇の水やり（ Muse ）（金曜日）", memo)
        self.assertNotIn("メモに入っていない言葉", self.replies_to(second.id)[0].body)

    # 2026-12-28 に Mac で返ってきた返事そのまま（1 通目の 3 回分と、2 通目）
    MAC_2 = (
        '了解しました。金曜日の水やりをメモに残します。\n\n'
        'MEMO: {"kind": "promise", "content": "町内の花壇の水やり（兄 Muse）", "when": "YYYY-MM-DD"}\n\n最後に、今日の日付を教えていただけますか？',
        'MEMO: {"kind": "promise", "content": "町内の花壇の水やり（兄 Muse）", "when": "YYYY-MM-DD"}',
        'MEMO: {"kind": "fact", "content": "町内の花壇の水やり（兄 Muse）"}',
        'MEMO: {"kind": "fact", "content": "園芸用のはさみは物置の赤い箱にある"}',
    )

    def test_words_of_the_rejected_reply_come_back_when_only_the_memo_is_left(self):
        caller = FakeCaller(*self.MAC_2)
        w = self.watcher(caller)
        first = self.post("町内の花壇の水やりは金曜日やで。これをメモして覚えておいて。最後に一言ちょうだい。")
        w.run_once()
        got = self.replies_to(first.id)[0]
        self.assertEqual(got.memo, ("事実: 町内の花壇の水やり（兄 Muse）（金曜日）",))
        self.assertEqual(got.body, "了解しました。\n\n最後に、今日の日付を教えていただけますか？")
        self.post("園芸用のはさみは物置の赤い箱にあるで。これもメモしておいて。最後に一言ちょうだいね。")
        w.run_once()
        shown = [m["content"] for m in caller.calls[-1]["messages"] if m["role"] == "assistant"]
        self.assertTrue(shown[0].startswith("了解しました。"), shown)  # 次の手紙の見本も、メモの行だけにならない

    def test_words_that_only_claim_a_memo_are_not_brought_back(self):
        memo = 'MEMO: {"kind": "%s", "content": "水やりは金曜日"%s}'
        w = self.watcher(FakeCaller("メモしました。\n" + memo % ("promise", ', "when": "YYYY-MM-DD"'), memo % ("fact", "")))
        letter = self.post("水やりは金曜日やで。メモしておいて。")
        w.run_once()
        self.assertEqual(self.replies_to(letter.id)[0].body, "（メモに書きました: 事実: 水やりは金曜日）")

    def test_words_in_the_corrected_reply_win(self):
        memo = 'MEMO: {"kind": "%s", "content": "水やりは金曜日"%s}'
        w = self.watcher(FakeCaller("暑そうですね。\n" + memo % ("promise", ', "when": "YYYY-MM-DD"'), "水やり、応援しています。\n" + memo % ("fact", "")))
        letter = self.post("水やりは金曜日やで。メモしておいて。一言ちょうだい。")
        w.run_once()
        self.assertEqual(self.replies_to(letter.id)[0].body, "水やり、応援しています。")

    def test_unclear_word_is_told_in_the_reply_but_not_in_the_history(self):
        w = self.watcher(FakeCaller('よさそうな店ですね。\nMEMO: {"kind": "fact", "content": "コーヒー豆の店は駅前"}'))
        letter = self.post("コーヒー豆の店は駅前やと山田さんに聞いたで。メモしておいて。")
        w.run_once()
        body = self.replies_to(letter.id)[0].body
        self.assertIn("（メモに入っていない言葉があります: 「山田さん」）", body)
        self.assertEqual(as_written(body), "よさそうな店ですね。")

    def test_memo_propose_tool_is_filled_too(self):
        w = self.watcher(FakeCaller(
            'TOOL: {"name": "memo_propose", "arguments": {"kind": "fact", "content": "町内の花壇の水やり"}}', "覚えておきますね。"))
        self.post("町内の花壇の水やりは金曜日やで。メモしておいて。")
        with mock.patch("dekimai.watcher.select_tools", return_value=[memo_propose.TOOL]):
            w.run_once()
        self.assertIn("水やり（金曜日）", self.memo_path.read_text(encoding="utf-8"))

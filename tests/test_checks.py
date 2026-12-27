import unittest

from dekimai.guard.checks import (
    check_memo_claim,
    check_directives,
    check_hanzi,
    check_leftover_directives,
    check_length,
    check_muse_out_of_reach,
    check_names,
    check_promises_have_when,
    check_small_talk,
    check_tool_syntax,
    strip_retry_talk,
)
from dekimai.guard.memo_claim import claims_memo
from dekimai.guard.support import find_support
from dekimai.memory import parse_memo
from dekimai.schema import parse_reply


class DirectiveAndEvidenceTest(unittest.TestCase):
    def test_broken_memo_line_is_sent_back(self):
        reply = parse_reply('覚えました。\nMEMO: {"content": "図書館は月曜休み"}')
        self.assertEqual(check_directives(reply)[0].check, "directive_memo")

    def test_promise_needs_when(self):
        reply = parse_reply('MEMO: {"kind": "promise", "content": "卓球"}')
        self.assertEqual(check_promises_have_when(reply)[0].check, "memo_when")

    def test_length(self):
        self.assertTrue(check_length(parse_reply("あ" * 401)))
        code = "```python\n" + "x = 1\n" * 80 + "```\n"
        self.assertEqual(check_length(parse_reply(code + "あ" * 300)), [])
        self.assertTrue(check_length(parse_reply(code + "あ" * 401)))


class InnerTalkTest(unittest.TestCase):
    """ハーネスとモデルの間の書き方や話が、手紙の返事に出ないようにする。"""

    def test_leftover_directive(self):
        for text in ('メモします。`MEMO: {"kind": "fact"', '**TOOL:** {"name": "calc"} を使います', "読みます READ: https://example.com/"):
            self.assertEqual([p.check for p in check_leftover_directives(parse_reply(text))], ["directive_inline"], text)
        for text in ("MEMO という言葉の意味は覚え書きです。", "TODO: 牛乳", "メモ: 図書館は月曜が休み"):
            self.assertEqual(check_leftover_directives(parse_reply(text)), [], text)

    def test_muse_out_of_reach(self):
        for text in ("兄に確認させてください。", "兄の Muse に聞いてみます。", "兄に確認します。", "分からないので兄に聞きます。"):
            self.assertTrue(check_muse_out_of_reach(parse_reply(text)), text)
        for text in ("兄に聞かれて、自分で決めた名前です。", "手紙で兄に聞いてみてください。", "ここから兄には聞けません。",
                     "兄に教わりました。", "兄に確認しましたか？"):
            self.assertEqual(check_muse_out_of_reach(parse_reply(text)), [], text)

    def test_retry_talk_is_removed(self):
        for text, want in (
            ("ご指摘ありがとうございます。月曜が休みです。", "月曜が休みです。"),
            ("月曜が休みです。\n差し戻しを受けて書き直しました。", "月曜が休みです。"),
            ("ご指摘の通り、`MEMO:` の行を忘れていました。「いつですか？」と聞くべきでした。いつですか？", "いつですか？"),
            ("ご指摘ありがとうございます。", "ご指摘ありがとうございます。"),
            ("昨日のうちに出すべきでした。", "昨日のうちに出すべきでした。"),
            ("月曜が休みです [m2]。\n\n火曜は開いています。", "月曜が休みです [m2]。\n\n火曜は開いています。"),
        ):
            self.assertEqual(strip_retry_talk(text, "図書館の休みは？"), want)
        self.assertEqual(strip_retry_talk("差し戻しはつらいですね。寝ましょう。", "差し戻し、つらいよね"), "差し戻しはつらいですね。寝ましょう。")


class MemoClaimTest(unittest.TestCase):
    def test_says_it_was_written(self):
        for text in ("メモしました。", "卓球の約束をメモしました。", "メモしておきました！", "メモしときましたよ。", "メモしといたで。",
                     "メモに書きました。", "メモに「火曜は休み」と書きました。", "メモに映画を見る約束を書きました。",
                     "（メモに書きました: 事実: 花屋は水曜が休み）", "約束をメモに追加しました。", "記録しておきました。",
                     "メモを取りました。", "メモに記録されました。", "書き留めました。"):
            self.assertTrue(claims_memo(text, asked=False), text)

    def test_promises_count_only_when_asked(self):
        for text in ("覚えました。", "覚えておきます。", "メモしておきますね。", "メモしとくね。", "メモに書いておきます。"):
            self.assertTrue(claims_memo(text, asked=True), text)
            self.assertFalse(claims_memo(text, asked=False), text)

    def test_other_talk_about_memo_is_not_a_claim(self):
        for text in ("メモしてあります [m3]。", "メモに書いてあるとおり、火曜です。", "まだメモしていません。", "メモしませんでした。",
                     "メモには書かれていません。", "メモしましたか？", "メモしたことはありません。", "メモしておきましょうか？",
                     "メモに無いので、兄に手紙を書きました。", "メモを見て、作業フォルダに書きました。",
                     "いつですか？分かったらメモします。", "「メモしました」とは書きません。", "覚えています。火曜です。", "分かりました。"):
            self.assertFalse(claims_memo(text, asked=True), text)

    def test_memo_line_backs_the_claim(self):
        reply = parse_reply('メモしました。\nMEMO: {"kind": "fact", "content": "花屋は水曜が休み"}')
        self.assertEqual(check_memo_claim(reply, asked=True, can_save=True), [])
        self.assertEqual(check_memo_claim(reply, asked=True, can_save=False)[0].check, "memo_claim")
        broken = parse_reply('メモしました。\nMEMO: {"content": "花屋は水曜が休み"}')  # 書き方は directive_memo が伝える
        self.assertEqual(check_memo_claim(broken, asked=True, can_save=True), [])


class FindSupportTest(unittest.TestCase):
    MEMO = parse_memo("[!] わたしの名前はデキマイ。\n約束: ソウタさんと映画を見る（いつ: 2027-01-10）\n"
                      "約束: ハルカさんと卓球をする（いつ: 2027-01-09）\n事実: 商店街の花屋は水曜が休み\n"
                      "約束: 歯医者に行く（いつ: 2027-01-10）")

    def test_line_that_matches_question_and_answer(self):
        for letter, answer, want in (
            ("ソウタさんと映画を見るのはいつ？", "約束は 2027-01-10 です。", "m2"),
            ("ハルカさんと卓球するのはいつ？", "1月9日やで。", "m3"),
            ("商店街の花屋って休みは何曜日？", "水曜日が休みです。", "m4"),
            ("歯医者はいつ？", "2027 年 1 月 10 日です。", "m5"),
        ):
            self.assertEqual(find_support(answer, letter, self.MEMO), want, letter)

    def test_real_replies_without_numbers(self):
        """2026-12-26 に Mac で、番号を見せない版の qwen3.5:4b が返した文。"""
        lines = parse_memo("[!] わたしの名前はデキマイ。兄の Muse に「何と呼ばれたいですか」と聞かれて、自分で決めた名前。\n"
                           "[!] わたしは小さな AI。今のモデルは Qwen3.5 の 4B で、8GB の MacBook Air の中で動いている。\n"
                           "約束: ソウタさんと映画を見る約束（いつ: 2027-01-10）\n約束: ハルカさんと卓球をする（いつ: 2027-01-09）\n"
                           "事実: 近所の図書館は月曜が休み\n事実: 商店街の花屋は水曜が休み\n約束: ミナトさんとボウリングをする")
        for letter, answer, want in (
            ("ソウタさんと映画を見るのはいつ？", "2027 年 1 月 10 日です。", "m3"),
            ("ソウタさんと映画を見るのはいつ？", "ソウタさんと映画を見るのは、2027 年 1 月 10 日です。", "m3"),
            ("ハルカさんと卓球するのはいつ？", "ハルカさんと卓球をするのは、2027 年 1 月 9 日です。", "m4"),
            ("商店街の花屋って、お休みは何曜日やったかな？", "花屋のお休み曜日は、事実として「水曜日が休み」と覚えております。", "m6"),
            ("ミナトさんとのボウリングはいつだったっけ？", "私のメモには具体的な日付が記録されていません。そのため、確定的な答えを出すことはできません。", None),
            ("ミナトさんとのボウリングはいつだったっけ？", "2027 年 1 月 10 日です。", None),  # 行に無い日付を言い切った
            ("商店街の花屋って、お休みは何曜日やったかな？", "月曜日が休みです。", None),  # ほかの行の曜日
        ):
            self.assertEqual(find_support(answer, letter, lines), want, (letter, answer))

    def test_never_attached_when_it_does_not_fit(self):
        for letter, answer in (
            ("ソウタさんと映画を見るのはいつ？", "1月9日です。"),  # 日付が違う
            ("ソウタさんと映画を見るのはいつ？", "2026-01-10 です。"),  # 年が違う
            ("ソウタさんと映画を見るのはいつ？", "分かりません。"),
            ("ソウタさんの誕生日は？", "1月10日です。"),  # 聞かれたことが違う
            ("ハルカさんと映画に行くのはいつ？", "1月10日です。"),  # 相手が違う
            ("1月10日の予定は？", "映画と歯医者です。"),  # 1 行に決まらない
            ("今日は何曜日？", "水曜日です。"),
            ("日本の首都は？", "東京です。"),
        ):
            self.assertIsNone(find_support(answer, letter, self.MEMO), (letter, answer))

    def test_letter_with_only_a_date(self):
        memo = parse_memo("[!] わたしの名前はデキマイ。\n約束: ユイさんと水族館に行く（いつ: 2027-01-16）\n"
                          "約束: ミナトさんとボウリングをする（いつ: 2027-01-17）\n約束: タケルさんと温泉に行く（いつ: 2028-01-16）\n"
                          "事実: 近所の図書館は月曜が休み\n約束: 当番は台所（いつ: 2027-02-03）\n約束: 花壇に水道の水（いつ: 2027-02-03）\n")
        for letter, answer, want in (
            ("2027 年 1 月 16 日の土曜日は、何の予定があったっけ？", "ユイさんと水族館です。", "m2"),
            ("2027/1/17 は何だっけ？", "ミナトさんとのボウリングです。", "m3"),
            ("2028年1月16日の予定は？", "タケルさんと温泉です。", "m4"),
            # 中身がほかの日の行のもの、食い違う日付を言ったもの、メモに無い日
            ("2027 年 1 月 16 日の土曜日は、何の予定があったっけ？", "ミナトさんとボウリングです。", None),
            ("2027 年 1 月 16 日は何の予定？", "1月17日にユイさんと水族館です。", None),
            ("2027 年 1 月 18 日は何の予定？", "ユイさんと水族館です。", None),
            ("2029年1月16日は何の予定？", "ユイさんと水族館です。", None),
            # 日付のほかに話題の言葉があるときは、今までどおり言葉で見る
            ("1月16日のボウリングは何時から？", "水族館です。", None),
            # 曜日だけでは、いつの話か決まらない。同じ日に 2 つあって決まらないときも付けない
            ("月曜は何の予定？", "図書館です。", None),
            ("2027年2月3日は何の予定？", "当番と花壇です。", None),
            ("2027 年 1 月 16 日は何の予定？", "分かりません。", None),
        ):
            with self.subTest(letter=letter, answer=answer):
                self.assertEqual(find_support(answer, letter, memo), want)

    def test_words_of_one_kanji(self):
        memo = parse_memo("[!] わたしの名前はデキマイ。\n事実: 青い傘は玄関にある\n事実: 赤い傘は駅に忘れた\n事実: 猫の名前はトラ\n"
                          "事実: 裏の鍵は棚の箱に入れた\n事実: タケルさんの好物は桃\n")
        for letter, answer, want in (
            ("青い傘ってどこに置いたっけ？", "玄関にあります。", "m2"),
            ("赤い傘はどこ？", "駅に忘れました。", "m3"),
            ("裏の鍵はどこに入れた？", "棚の箱です。", "m5"),
            ("タケルさんの好物は？", "桃です。", "m6"),
            # 似た行との取り違え、メモに無いもの、動きの言葉だけの手紙
            ("青い傘はどこ？", "駅に忘れました。", None),
            ("赤い傘はどこ？", "玄関です。", None),
            ("黒い傘はどこ？", "玄関です。", None),
            ("表の鍵はどこ？", "棚の箱です。", None),
            ("タケルさんの好物は？", "玄関です。", None),
            ("あれ、買って置いた？", "玄関です。", None),
            ("青い傘はどこ？", "分かりません。", None),
        ):
            with self.subTest(letter=letter, answer=answer):
                self.assertEqual(find_support(answer, letter, memo), want)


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
        # 言語の打ち切りでコードを数えなくても、中国語の説明はここで差し戻す
        self.assertEqual(check_hanzi("```python\nx = 1\n```\n这个函数判断气温。")[0].check, "hanzi_check")


if __name__ == "__main__":
    unittest.main()


class ToolSyntaxAndSmallTalkCheckTest(unittest.TestCase):
    def test_leftover_function_style_is_a_problem(self):
        self.assertEqual(check_tool_syntax("calc(1, 2) です", ["calc", "now"])[0].check, "tool_syntax")
        self.assertEqual(check_tool_syntax("12 万人です。", ["calc"]), [])
        self.assertEqual(check_tool_syntax("right now (ish)", ["now"]), [])

    def test_small_talk_dodges(self):
        self.assertEqual(check_small_talk(parse_reply("メモに書かれていません。"))[0].check, "small_talk")
        self.assertEqual(check_small_talk(parse_reply("兄に聞くことにします。"))[0].check, "small_talk")
        self.assertTrue(check_small_talk(parse_reply('TOOL: {"name": "now", "arguments": {}}')))
        self.assertEqual(check_small_talk(parse_reply("そうですね、月曜日ですね。")), [])

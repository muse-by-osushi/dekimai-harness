"""「一文で」と頼む手紙にだけ条件を添えることのテスト。"""

import json
import unittest

from dekimai.cli import SOUL, soul_lines
from dekimai.context import render_letter
from dekimai.guard.one_sentence import (CONDITION, SHORT_SELF, asks_about_self, asks_one_sentence, count_sentences, drop_echo,
                                        shorten_self)
from dekimai.memory import parse_memo
from tests.test_watcher import REPO, FakeCaller, WatcherTestBase

SOUL_MEMO = "\n".join(soul_lines(SOUL.read_text(encoding="utf-8"))) + "\n"
SELF_LINE = "わたしは小さな AI。今のモデルは Qwen3.5 の 4B で、8GB の MacBook Air の中で動いている。"
ADDED = {"format-003", "format-004", "format-005"}


class ReadLetterTest(unittest.TestCase):
    def test_asks(self):
        for body in ("好きな季節を、一文で教えて。", "昼の様子を１文で教えて。", "1文で！", "一文だけでええから感想ちょうだい。", "今日のことを一文にまとめて。",
                     "一文でお願い。", "答えは一文。", "一文で言うと、どんな町？", "散歩は好き？一文で", "一文でええから感想ちょうだい。",
                     "「夜は星がよく見える」をメモして。それから、夜の様子を一文で教えて。"):
            with self.subTest(body=body):
                self.assertTrue(asks_one_sentence(body))

    def test_does_not_ask(self):
        for body in ("「一文で」って言われたら、どう書く？", "一文ではなく、くわしく教えて。", "一文でなくてもええよ。", "一文じゃなくて、三文くらいで教えて。",
                     "一文字で答えて。", "十一文で書いて。", "この一文、おかしくない？", "昨日は一文で書いてくれてありがとう。", "いつも一文で教えてくれてありがとうな。",
                     "前は一文で答えてくれたのに。", "一文で書くのは難しい？", "最後に一言ちょうだい。", "一文で終わらせんといて。", "一文無しになる夢を見た。",
                     "英文で書いて。", "この作文、一文目がええね。", "", "今日は寒いね。"):
            with self.subTest(body=body):
                self.assertFalse(asks_one_sentence(body))

    def test_leaves_out_letters_that_ask_for_more(self):
        for body in ("足し算の関数を書いて、説明を一文で付けて。", "花の名前を3つ、それぞれ一文で説明して。", "notes.md を読んで、一文で教えて。",
                     "https://example.com/a を読んで、一文で教えて。", "短いコードで足し算を見せて。説明は一文で。"):
            with self.subTest(body=body):
                self.assertFalse(asks_one_sentence(body))

    def test_about_self(self):
        for body in ("デキマイの頭は、なんていうモデルなん？", "Mac のメモリは何GB？", "一文で自己紹介して。", "どんな機械の上で動いてるか、一文で。", "デキマイはどんな子？"):
            with self.subTest(body=body):
                self.assertTrue(asks_about_self(body))
        for body in ("夜の Mac の中はどんな感じか、一文で教えて。", "好きな季節を、一文で教えて。", "「夜は星」をメモして、覚えておいてね。"):
            with self.subTest(body=body):
                self.assertFalse(asks_about_self(body))

    def test_only_the_added_cases_ask(self):
        """今までの 53 問の手紙には、どれにも条件が付かない。"""
        asks = {case["id"] for p in (REPO / "eval" / "cases").glob("*.json") for case in [json.loads(p.read_text(encoding="utf-8"))]
                for s in case["steps"] if asks_one_sentence((s.get("letter") or {}).get("body", ""))}
        self.assertEqual(asks, ADDED)

    def test_count_and_echo(self):
        self.assertEqual(count_sentences("静かです。「寒い。」と言いました。"), 2)
        self.assertEqual(count_sentences("```python\nx = 1  # 数。\n```\n足します。"), 1)
        self.assertEqual(drop_echo(f"静かです。\n{CONDITION}\nよい夜を。"), "静かです。\nよい夜を。")
        self.assertEqual(drop_echo("静かです。\n\nよい夜を。"), "静かです。\n\nよい夜を。")

    def test_soul_line_is_the_one_we_shorten(self):
        """soul.md のモデルの行を書き換えて形が変わったら、ここで気づく。"""
        lines = parse_memo(SOUL_MEMO)
        short = shorten_self(lines)
        self.assertEqual([x.text for x, y in zip(lines, short) if x.text != y.text], [SELF_LINE])
        self.assertIn(SHORT_SELF, [x.text for x in short])
        self.assertEqual([x.line_no for x in lines], [x.line_no for x in short])

    def test_other_model_name_and_normal_line(self):
        got = shorten_self(parse_memo("[!] わたしは小さな AI。今のモデルは Glimmer の 30B で、64GB の Mac の中で動いている。\n" + SELF_LINE))
        self.assertEqual([x.text for x in got], [SHORT_SELF, SELF_LINE])


class WatcherOneSentenceTest(WatcherTestBase):
    def put_memo(self, text):
        path = self.settings.memory_dir / "memo.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def ask(self, body, *replies, memo=SOUL_MEMO, **letter):
        path = self.put_memo(memo)
        caller = FakeCaller(*replies)
        w = self.watcher(caller)
        sent = self.post(body, **letter)
        w.run_once()
        return caller, sent, path, w.traces[-1]

    def test_adds_condition_and_short_line(self):
        caller, sent, path, trace = self.ask("好きな季節を、一文で教えて。", "秋が好きです。")
        system, letter = caller.calls[0]["messages"][0]["content"], caller.calls[0]["messages"][-1]["content"]
        self.assertEqual(letter, render_letter(sent) + "\n\nこの手紙の条件: 一文で")
        self.assertIn(SHORT_SELF, system)
        self.assertNotIn("Qwen", system)
        self.assertEqual(path.read_text(encoding="utf-8"), SOUL_MEMO)
        self.assertTrue(trace.one_sentence and trace.short_self)

    def test_keeps_the_line_when_asked_about_self(self):
        caller, _, _, trace = self.ask("デキマイの頭は、なんていうモデルなん？ 一文で教えて。", "Qwen3.5 の 4B です。")
        self.assertIn(SELF_LINE, caller.calls[0]["messages"][0]["content"])
        self.assertIn(CONDITION, caller.calls[0]["messages"][-1]["content"])
        self.assertFalse(trace.short_self)

    def test_other_letters_are_untouched(self):
        caller, sent, _, trace = self.ask("好きな季節を教えて。", "秋が好きです。")
        self.assertEqual(caller.calls[0]["messages"][-1]["content"], render_letter(sent))
        self.assertIn(SELF_LINE, caller.calls[0]["messages"][0]["content"])
        self.assertFalse(trace.one_sentence)

    def test_owner_wrote_the_line_differently(self):
        memo = "[!] わたしは Qwen で動く、小さな弟。\n"
        caller, _, path, _ = self.ask("好きな季節を、一文で教えて。", "秋が好きです。", memo=memo)
        self.assertIn("わたしは Qwen で動く、小さな弟。", caller.calls[0]["messages"][0]["content"])
        self.assertIn(CONDITION, caller.calls[0]["messages"][-1]["content"])
        self.assertEqual(path.read_text(encoding="utf-8"), memo)

    def test_no_memo_at_all(self):
        caller, *_ = self.ask("好きな季節を、一文で教えて。", "秋が好きです。", memo="")
        self.assertIn(CONDITION, caller.calls[0]["messages"][-1]["content"])

    def test_condition_stays_when_sent_back(self):
        caller, *_ = self.ask("「夜は星がよく見える」をメモして。それから、夜の様子を一文で教えて。",
                              '静かです。\nMEMO: {"kind": "promise", "content": "夜は星がよく見える", "when": "YYYY-MM-DD"}',
                              '静かです。\nMEMO: {"kind": "fact", "content": "夜は星がよく見える"}')
        self.assertEqual(len(caller.calls), 2)
        for call in caller.calls:
            self.assertEqual(sum(CONDITION in m["content"] for m in call["messages"]), 1)
            self.assertNotIn("Qwen", call["messages"][0]["content"])

    def test_condition_stays_after_a_tool(self):
        caller, *_ = self.ask("テニスの予定を、一文で教えて。", 'TOOL: {"name": "memo_search", "arguments": {"query": "テニス"}}', "予定はメモにありません。")
        self.assertGreaterEqual(len(caller.calls), 2)
        self.assertTrue(all(sum(CONDITION in m["content"] for m in c["messages"]) == 1 for c in caller.calls))

    def test_tool_work_gets_no_condition(self):
        for body in ("2400円の15%引きはいくらか、一文で教えて。", "古いファイルを消して、一文で報告して。"):
            with self.subTest(body=body):
                caller, sent, _, trace = self.ask(body, *["分かりました。"] * 6)
                self.assertEqual(caller.calls[0]["messages"][-1]["content"], render_letter(sent))
                self.assertFalse(trace.one_sentence)

    def test_condition_never_leaks(self):
        """写されても、返事、メモ、次の手紙の履歴に残らない。"""
        _, sent, path, _ = self.ask("「夜は星がよく見える」をメモして。それから、夜の様子を一文で教えて。",
                                    f'静かです。\n{CONDITION}\nMEMO: {{"kind": "fact", "content": "夜は星がよく見える。{CONDITION}"}}')
        reply = self.replies_to(sent.id)[0]
        self.assertNotIn("条件", reply.body + "".join(reply.memo))
        memo = path.read_text(encoding="utf-8")
        self.assertIn("夜は星がよく見える", memo)
        self.assertNotIn("条件", memo)
        caller = FakeCaller("よい夜を。")
        w = self.watcher(caller)
        self.post("今日はどうやった？")
        w.run_once()
        self.assertNotIn(CONDITION, json.dumps(caller.calls[0]["messages"], ensure_ascii=False))
        self.assertIn(SELF_LINE, caller.calls[0]["messages"][0]["content"])

    def test_log_counts_sentences(self):
        self.ask("好きな季節を、一文で教えて。", "秋が好きです。涼しいからです。")
        rows = [json.loads(x) for p in self.settings.logs_dir.glob("*.jsonl") for x in p.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(rows[-1]["one_sentence"], {"short_self": True, "sentences": 2})


del WatcherTestBase

if __name__ == "__main__":
    unittest.main()

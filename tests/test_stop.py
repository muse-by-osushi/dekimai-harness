import unittest

from dekimai.guard.stop import StopGuard, StopReason


class StopGuardTest(unittest.TestCase):
    def test_short_japanese_reply_passes(self):
        g = StopGuard(started_at=0.0)
        self.assertIsNone(g.feed("日曜日です。", now=1.0))

    def test_max_chars(self):
        g = StopGuard(max_chars=10, started_at=0.0)
        self.assertEqual(g.feed("あ" * 11, now=1.0), StopReason.MAX_CHARS)

    def test_max_seconds(self):
        g = StopGuard(max_seconds=5, started_at=0.0)
        self.assertEqual(g.feed("あ", now=6.0), StopReason.MAX_SECONDS)

    def test_repeated_wait(self):
        # 暫定版で「Wait」が約 70 回出た独り言
        g = StopGuard(started_at=0.0, expect_japanese=False)
        reason = None
        for i in range(20):
            reason = g.feed(f"Wait, let me check step {i}. ", now=1.0)
            if reason:
                break
        self.assertEqual(reason, StopReason.REPEATED_WORD)

    def test_repeated_sentence(self):
        g = StopGuard(started_at=0.0)
        self.assertEqual(g.feed("確認します。" * 4, now=1.0), StopReason.REPEATED_SENTENCE)

    def test_wrong_language(self):
        g = StopGuard(started_at=0.0, language_check_after=50)
        text = "The population of Japan is about one hundred twenty million people as of now. "
        self.assertEqual(g.feed(text, now=1.0), StopReason.WRONG_LANGUAGE)

    # ---------- コードの入った返事 ----------

    CODE = ("def check_passing_score(score):\n    if score >= 60:\n        return True\n    else:\n        return False\n\n"
            "print(check_passing_score(75))\nprint(check_passing_score(40))\n")
    ENGLISH = ("The temperature is checked against the limit and the answer is given back to the caller. "
               "When the value is high enough the result is true, otherwise the result is false in every case. "
               "This keeps the function short and easy to read for everyone who opens the file later.")

    def stream(self, text, step=3, **kw):
        """返事を少しずつ流し、止まった理由を返す（本物と同じで、途中でも毎回見る）。"""
        g = StopGuard(started_at=0.0, **kw)
        for i in range(0, len(text), step):
            reason = g.feed(text[i:i + step], now=1.0)
            if reason:
                return reason
        return None

    def test_code_in_a_japanese_reply_is_not_stopped(self):
        head, tail = "関数を書きました。\n\n", "\n75 点は True、40 点は False です。60 点以上かどうかを調べる関数です。"
        for name, code in {
            "python": f"```python\n{self.CODE}```\n",
            "javascript": "```javascript\nfunction grade(score) {\n    if (score >= 80) return 'A';\n    if (score >= 60) return 'B';\n"
                          "    return 'C';\n}\n\nconsole.log('grade(85):', grade(85));\nconsole.log('grade(65):', grade(65));\n```\n",
            "言語の名前なし": f"```\n{self.CODE}```\n",
            "2 つの囲み": f"```python\n{self.CODE}```\n次に、使い方です。\n```python\n{self.CODE}```\n",
        }.items():
            for text in (head + code + tail, code + tail, head + tail + code):
                self.assertGreater(len(text), 200)
                with self.subTest(name, text=text[:12]):
                    self.assertIsNone(self.stream(text))

    def test_names_of_functions_and_tool_lines_are_not_counted(self):
        self.assertIsNone(self.stream("関数 `check_passing_score` は、`score` を受け取ります。\n"
                                      + "".join(f"`check_passing_score({n})` は `{n >= 60}` です。\n" for n in range(40, 80, 5))))
        tool = 'TOOL: {"name": "write_file", "arguments": {"path": "score.py", "content": "' + self.CODE.replace("\n", "\\n") + '"}}'
        self.assertIsNone(self.stream(tool))

    def test_english_reply_is_still_stopped(self):
        for text in (self.ENGLISH, f"```python\n{self.CODE}```\n{self.ENGLISH}", f"{self.ENGLISH}\n```python\n{self.CODE}```",
                     f"はい。\n`is_hot` {self.ENGLISH}"):
            with self.subTest(text[:12]):
                self.assertEqual(self.stream(text), StopReason.WRONG_LANGUAGE)

    def test_other_limits_still_work_inside_code(self):
        self.assertEqual(self.stream("```python\n" + "".join(f"x{i} = {i}\n" for i in range(500))), StopReason.MAX_CHARS)
        self.assertEqual(self.stream("```python\n" + "print(is_hot(35))\n" * 10), StopReason.REPEATED_SENTENCE)
        self.assertEqual(self.stream("```\n" + "".join(f"Wait, let me check step {i}. " for i in range(20))), StopReason.REPEATED_WORD)
        g = StopGuard(max_seconds=5, started_at=0.0)
        self.assertEqual(g.feed("```python\nx = 1", now=6.0), StopReason.MAX_SECONDS)


if __name__ == "__main__":
    unittest.main()

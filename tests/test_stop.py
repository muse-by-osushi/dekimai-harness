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


if __name__ == "__main__":
    unittest.main()

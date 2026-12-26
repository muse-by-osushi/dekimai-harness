"""コンソールの入力のテスト。本物の端末の代わりに pty を使う（日本語の変換そのものは Mac で確かめる）。"""

import codecs
import fcntl
import os
import pty
import select
import subprocess
import sys
import termios
import time
import unittest
from pathlib import Path

from dekimai.console_input import as_command, clean, compare_sent

REPO = Path(__file__).resolve().parent.parent


class Terminal:
    """小さな Python のプログラムを pty の中で動かし、キーを送って画面を読む。"""

    def __init__(self, code, args=()):
        master, slave = pty.openpty()
        self.master = master
        env = {**os.environ, "TERM": "xterm", "LANG": "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8", "PYTHONPATH": str(REPO)}
        argv = [sys.executable, "-c", code, *args] if code else [sys.executable, *args]
        self.proc = subprocess.Popen(argv, stdin=slave, stdout=slave, stderr=slave, env=env,
                                     start_new_session=True, close_fds=True,
                                     preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0))  # Ctrl+C が効くように
        os.close(slave)
        self.decode = codecs.getincrementaldecoder("utf-8")("replace").decode  # 1 文字が 2 回に分かれて届いてもよいように
        self.out = ""
        self.seen = 0

    def wait(self, word, timeout=10.0):
        """まだ見ていない出力に word が出るまで待つ。"""
        end = time.monotonic() + timeout
        while word not in self.out[self.seen:]:
            left = end - time.monotonic()
            if left <= 0:
                raise AssertionError(f"「{word}」が出ません: {self.out[self.seen:]!r}")
            if select.select([self.master], [], [], left)[0]:
                try:
                    self.out += self.decode(os.read(self.master, 65536))
                except OSError:
                    if word not in self.out[self.seen:]:
                        raise AssertionError(f"「{word}」の前に終わりました: {self.out!r}") from None
        self.seen = self.out.index(word, self.seen) + len(word)

    def keys(self, text):
        os.write(self.master, text.encode("utf-8"))

    def close(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        os.close(self.master)


READ = "from dekimai.console_input import read_message\nprint('READY')\n" \
       "while True:\n    t = read_message('> ')\n    if t is None: break\n    print('GOT', ascii(t))\n"


class ReadMessageTest(unittest.TestCase):
    def run_in_terminal(self, code):
        t = Terminal(code)
        self.addCleanup(t.close)
        return t

    def test_japanese_line_is_sent_on_enter_only(self):
        t = self.run_in_terminal(READ)
        t.wait("> ")
        t.keys("今日は図書館に")  # 確定した文字だけが届く
        time.sleep(0.3)
        self.assertNotIn("GOT", t.out)
        t.keys("行きました\r")
        t.wait("GOT " + ascii("今日は図書館に行きました"))

    def test_backspace_removes_one_japanese_character(self):
        t = self.run_in_terminal(READ)
        t.wait("> ")
        t.keys("東京都\x7f\r")
        t.wait("GOT " + ascii("東京"))

    def test_pasted_lines_become_one_message_after_y(self):
        t = self.run_in_terminal(READ)
        t.wait("> ")
        t.keys("牛乳\r卵\rパン")  # 最後の行に改行が無い貼り付け
        t.wait("3 行を 1 通にまとめて")
        time.sleep(0.2)
        t.keys("y\r")
        t.wait("GOT " + ascii("牛乳\n卵\nパン"))

    def test_pasted_lines_are_not_sent_without_y(self):
        t = self.run_in_terminal(READ)
        t.wait("> ")
        t.keys("牛乳\r卵\r")
        t.wait("[y/N]")
        time.sleep(0.2)
        t.keys("\r")
        t.wait("送りませんでした")
        t.wait("GOT ''")

    def test_interrupt_drops_the_line(self):
        t = self.run_in_terminal("from dekimai.console_input import read_message\n"
                                 "try:\n    read_message('> ')\nexcept KeyboardInterrupt:\n    print('INT')\n")
        t.wait("> ")
        t.keys("書きかけ")
        t.wait("書きかけ")
        time.sleep(0.2)  # 人の手と同じく、文字が画面に出てから押す
        t.keys("\x03")
        t.wait("INT")


class AskYesTest(unittest.TestCase):
    CODE = ("import time\nfrom dekimai.console_input import ask_yes, quiet_keys\n"
            "with quiet_keys():\n    print('WORKING', flush=True); time.sleep(0.8)\n"
            "print('ANSWER', ask_yes('消しますか？ [y/N] '))\n")

    def answer(self, keys, before=""):
        t = Terminal(self.CODE)
        self.addCleanup(t.close)
        t.wait("WORKING")
        if before:
            t.keys(before)
        t.wait("[y/N]")
        time.sleep(0.2)
        if keys:
            t.keys(keys)
        t.wait("ANSWER ")
        t.wait("e")
        return t

    def test_only_y_is_yes(self):
        for keys, want in (("y\r", "True"), ("\r", "False"), ("Y\r", "False"), ("yes\r", "False"), ("ｙ\r", "False"),
                           ("はい\r", "False"), ("n\r", "False"), ("\x03", "False"), ("\x04", "False"),
                           ("y\ry\r", "False")):
            with self.subTest(keys=keys):
                self.assertIn("ANSWER " + want, self.answer(keys).out)

    def test_keys_typed_before_the_question_are_dropped(self):
        t = Terminal(self.CODE)
        self.addCleanup(t.close)
        t.wait("WORKING")
        t.keys("y\ry\r")
        t.wait("[y/N]")
        time.sleep(0.5)
        self.assertNotIn("ANSWER", t.out)  # 先に打った y では決まらず、答えを待っている
        self.assertNotIn("y", t.out[t.out.index("WORKING"):t.out.index("消しますか")])  # 画面にも出ない
        t.keys("\r")
        t.wait("ANSWER False")

    def test_piped_y_is_not_accepted(self):
        out = subprocess.run([sys.executable, "-c", "from dekimai.console_input import ask_yes\nprint(ask_yes('? '))"],
                             input="y\n", capture_output=True, text=True, cwd=REPO).stdout
        self.assertIn("False", out)


class CheckToolTest(unittest.TestCase):
    def test_single_file_runs_alone_and_reports_wrong_sends(self):
        t = Terminal(None, ["-I", str(REPO / "dekimai" / "console_input.py")])
        self.addCleanup(t.close)
        t.wait("[1/5]")
        t.wait("> ")
        t.keys("今日は図書館に\r")  # 途中で送られた形
        t.wait("途中で切れた文")
        t.wait("> ")
        t.keys("今日は図書館に行きました\r")
        t.wait("[2/5]")
        t.wait("> ")
        t.keys("やりなおしました\r")  # 表記だけの違いは、誤送信に数えない
        t.wait("最後まで届いています")
        t.wait("[3/5]")
        t.wait("> ")
        t.keys("/skip\r")
        t.wait("[4/5]")
        t.wait("> ")
        t.keys("/quit\r")
        t.wait("NG 漢字の変換: 先に届いた文 1 件")
        t.wait("OK 変換のやめ直し")


class CompareSentTest(unittest.TestCase):
    def test_notation_and_cut_are_told_apart(self):
        want = "今日は図書館に行きました"
        for got, kind in (("今日は図書館に行きました", "same"), ("今日は図書館にいきました", "notation"),
                          ("今日は図書館に", "cut"), ("今日は", "cut"), ("今日はとしょかんに", "cut"),
                          ("きょうはとしょかんにいきました", "notation"), ("今日は図書館で行きました", "other")):
            with self.subTest(got):
                self.assertEqual(compare_sent(got, want), kind)
        self.assertEqual(compare_sent("東京都", "東京"), "other")
        self.assertEqual(compare_sent("日曜の朝１０時", "日曜の朝10時"), "same")
        self.assertEqual(compare_sent("日曜の10時", "日曜の朝10時"), "other")
        self.assertEqual(compare_sent("牛乳", "牛乳\n卵\nパン"), "cut")


class CleanTest(unittest.TestCase):
    def test_clean_drops_escape_and_direction_marks(self):
        self.assertEqual(clean("a\x1b[2Jb\u202ec\nd"), "a[2Jbc\nd")

    def test_full_width_command(self):
        self.assertEqual(as_command("／ｍｏｄｅｌ　x"), "/model x")
        self.assertEqual(as_command("今日／明日"), "今日／明日")


if __name__ == "__main__":
    unittest.main()

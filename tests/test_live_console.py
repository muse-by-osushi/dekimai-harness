"""動いているデキマイと話すコンソールのテスト。本物の見張りを別のスレッドで動かし、頭と Ollama は偽物。"""

import io
import json
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest import mock

from dekimai import cli
from dekimai import live_console as module
from dekimai.config import ConfigError, load_model_config, load_settings
from dekimai.console import Closed, Screen
from dekimai.live_console import ID_RE, LiveConsole
from dekimai.lock import AlreadyRunningError, watcher_lock, watcher_running
from dekimai.mailbox import Letter, format_letter, parse_letter, write_atomic
from dekimai.watcher import Watcher
from tests.test_console import FakeHost, SMALL, StreamCaller

REPO = Path(__file__).resolve().parent.parent
QWEN = load_model_config(REPO / "models" / "qwen3.5-4b.toml")
DELETE = 'TOOL: {"name": "delete_file", "arguments": {"path": "%s"}}'


class LiveBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "data" / "settings.toml"
        with redirect_stdout(io.StringIO()):
            cli.main(["--settings", str(self.path), "init-data"])
        self.assertEqual(load_settings(self.path, repo_root=REPO).data_dir.resolve(), self.path.parent.resolve())
        self.settings = replace(load_settings(self.path, repo_root=REPO), morning_summary_at="")
        self.settings.workspace_dir.mkdir(parents=True, exist_ok=True)
        self.host = FakeHost(loaded=[QWEN.model])
        self.asked = []
        self.stop = threading.Event()
        self.thread = None
        self.addCleanup(self.halt)

    # ---- 見張り ----

    def start(self, *replies):
        self.caller = StreamCaller(*replies)
        self.stop.clear()
        ready = threading.Event()

        def loop():
            with watcher_lock(self.settings.data_dir):
                w = Watcher(self.settings, caller=self.caller, echo=False)
                ready.set()
                while not self.stop.is_set():
                    w.run_once()
                    time.sleep(0.01)

        self.thread = threading.Thread(target=loop, daemon=True)
        self.thread.start()
        self.assertTrue(ready.wait(5))

    def halt(self):
        self.stop.set()
        if self.thread is not None:
            self.thread.join(10)
            self.thread = None

    # ---- コンソール ----

    def console(self, answers=(), sleep=None, ask=None):
        answers = list(answers)
        self.out = io.StringIO()

        def reply(question):
            self.asked.append(question)
            return answers.pop(0)

        return LiveConsole(self.settings, QWEN, host=self.host, screen=Screen(self.out, live=False),
                           ask=ask or reply, sleep=sleep or (lambda _: time.sleep(0.01)))

    def talk(self, *lines, answers=(), console=None):
        lines = list(lines)
        c = console or self.console(answers)
        code = c.run(read=lambda _: lines.pop(0) if lines else None)
        return code, self.out.getvalue()

    def letter(self, letter_id, sender, body, reply_to=None, kind="質問"):
        write_atomic(self.settings.mailbox_in / f"{letter_id}-{sender}.md", format_letter(Letter(
            id=letter_id, sender=sender, to="dekimai", kind=kind, reply_to=reply_to,
            created_at=datetime.now().astimezone().isoformat(timespec="seconds"), body=body)))

    def file(self, name, body="中身"):
        p = self.settings.workspace_dir / name
        p.write_text(body, encoding="utf-8")
        return p

    def until(self, f, limit=10):
        end = time.monotonic() + limit
        while not f():
            self.assertLess(time.monotonic(), end, "待ちすぎました")
            time.sleep(0.01)


class TalkTest(LiveBase):
    def test_letter_and_reply(self):
        """発言は持ち主の手紙として残り、返事が画面に出る。"""
        self.start("はい、元気です。")
        code, out = self.talk("元気？")
        self.assertEqual(code, 0)
        self.assertIn("■ 返事\nはい、元気です。", out)
        (path,) = self.settings.mailbox_done.glob("*.md")
        sent = parse_letter(path.read_text(encoding="utf-8"))
        self.assertTrue(ID_RE.fullmatch(sent.id))
        self.assertEqual((sent.sender, sent.kind, sent.body), ("owner", "質問", "元気？"))

    def test_same_prompt_as_a_letter(self):
        """コンソールの発言と、持ち主の手紙とで、頭に渡る文が同じ。"""
        self.start("はい。", "はい。")
        self.talk("元気？")
        by_console = self.caller.calls[0]
        for p in self.settings.mailbox_done.glob("*.md"):
            p.unlink()
        self.letter("20270101-090000-owner", "owner", "元気？")
        self.until(lambda: len(self.caller.calls) == 2)
        self.assertEqual(by_console, self.caller.calls[1])

    def test_memo_is_shared(self):
        self.start('メモしました。\nMEMO: {"kind": "fact", "content": "図書館は月曜が休み"}')
        _, out = self.talk("図書館は月曜が休み。メモしておいて", "/memo 図書館")
        self.assertIn("✎ メモに書きました: 事実: 図書館は月曜が休み", out)
        self.assertIn("図書館は月曜が休み", (self.settings.memory_dir / "memo.md").read_text(encoding="utf-8"))

    def test_two_letters_in_one_second(self):
        c = self.console()
        first = c._new_id()
        (self.settings.mailbox_done / f"{first}-owner.md").write_text("x", encoding="utf-8")
        self.assertNotEqual(first, c._new_id())

    def test_waits_behind_muse(self):
        """兄の手紙が先なら順番を待ち、兄の手紙にも返事が届く。"""
        gate = threading.Event()

        def slow(_):
            gate.wait(10)
            return "兄さん、元気です。"

        self.start(slow, "はい、います。")
        self.letter("20270101-090000-muse", "muse", "元気？")
        self.until(lambda: self.caller.calls)
        seen = []
        c = self.console(sleep=lambda _: (seen.append(c._status(c.current, 0.0)), gate.set(), time.sleep(0.01)))
        _, out = self.talk("いる？", console=c)
        self.assertIn("先に届いた手紙に返事を書いています。そのあとに続けます", seen)
        self.assertIn("はい、います。", out)
        self.assertNotIn("兄さん、元気です。", out)  # 兄への返事は出さない
        self.assertEqual(len(list(self.settings.mailbox_out.glob("*-to-muse.md"))), 1)


class LateTest(LiveBase):
    def test_old_replies_are_not_shown(self):
        """初めて開いたときに、前からある返事を出さない。"""
        self.start("前の返事です。", "はい。")
        self.letter("20270101-090000-console", "owner", "前の発言")
        self.until(lambda: list(self.settings.mailbox_done.glob("*.md")))
        _, out = self.talk("元気？")
        self.assertNotIn("前の返事です。", out)

    def test_ctrl_c_then_shown_next_time(self):
        """Ctrl+C で待つのをやめても手紙は生きていて、次に開いたときに返事が出る。2 度は出ない。"""
        gate = threading.Event()

        def slow(_):
            gate.wait(10)
            return "遅くなりました。"

        def interrupt(_):
            raise KeyboardInterrupt

        self.start(slow)
        _, out = self.talk("元気？", console=self.console(sleep=interrupt))
        self.assertIn("待つのをやめました", out)
        self.assertNotIn("遅くなりました。", out)
        self.assertEqual(self.host.log[-1][0], "load")  # 書いている途中なので下ろさない
        self.assertIn("下ろしませんでした", out)
        gate.set()
        self.until(lambda: not list(self.settings.mailbox_in.glob("*.md")))
        _, out = self.talk()
        self.assertIn("■ 前の発言「元気？」への返事\n遅くなりました。", out)
        _, out = self.talk()
        self.assertNotIn("遅くなりました。", out)

    def test_ctrl_c_then_shown_at_next_prompt(self):
        """待つのをやめた返事は、次の入力の前に、前の発言への返事として出る。"""
        gate, sleeps = threading.Event(), []

        def slow(_):
            gate.wait(10)
            return "遅くなりました。"

        def interrupt(_):
            sleeps.append(1)
            raise KeyboardInterrupt

        self.start(slow)
        c = self.console(sleep=interrupt)
        lines = ["元気？", ""]

        def read(_):
            if len(lines) == 1:
                gate.set()
                self.until(lambda: not list(self.settings.mailbox_in.glob("*.md")))
            return lines.pop(0) if lines else None

        c.run(read=read)
        self.assertEqual(len(sleeps), 1)
        self.assertIn("■ 前の発言「元気？」への返事\n遅くなりました。", self.out.getvalue())

    def test_answer_through_muse(self):
        """兄に聞いてから返ってきた答えも、あとから届いた返事として出る。"""
        self.start('TOOL: {"name": "ask_muse", "arguments": {"question": "卓球はいつ？"}}', "5月3日です。")
        _, out = self.talk("卓球の日を教えて")
        question = next(parse_letter(p.read_text(encoding="utf-8")) for p in self.settings.mailbox_out.glob("*-to-muse.md"))
        self.letter("20270102-090000-muse", "muse", "5月3日やで", reply_to=question.id, kind="返事")
        self.until(lambda: len(self.caller.calls) == 2 and not list(self.settings.mailbox_in.glob("*.md")))
        _, out = self.talk()
        self.assertIn("前の発言「卓球の日を教えて」への返事\n5月3日です。", out)

    def test_shown_mark_ahead_of_out(self):
        """out/ が片付けられて番号が戻っても、返事を見落とさない。"""
        (self.settings.data_dir / module.SHOWN_NAME).write_text('{"shown": 99}', encoding="utf-8")
        self.start("はい。")
        self.assertIn("■ 返事\nはい。", self.talk("元気？")[1])

    def test_error_letter_is_told(self):
        """何度やってもエラーの出る手紙は、保留にした知らせが届いて終わる。"""
        self.start(*[ValueError("だめ")] * 3)
        with mock.patch.object(module, "NO_REPLY_SECONDS", 5):
            _, out = self.talk("元気？")
        self.assertIn("3 回やっても終わりませんでした", out)


class ConfirmTest(LiveBase):
    def test_only_y_deletes_and_each_is_asked(self):
        a, b = self.file("a.txt"), self.file("b.txt")
        self.start(DELETE % "a.txt" + "\n" + DELETE % "b.txt")
        _, out = self.talk("作業フォルダの a.txt と b.txt を消して", answers=[True, False])
        self.assertEqual(len(self.asked), 2)
        self.assertFalse(a.exists())
        self.assertTrue(b.exists())
        self.assertIn("消すもの: workspace/a.txt", out)
        self.assertIn("承認されたので実行しました。結果: 消しました", out)
        self.assertIn("取りやめになりました", out)
        self.assertEqual(out.count("■ 報告"), 1)

    def test_changed_file_is_kept(self):
        """見せたあとに中身が変わったファイルは、y でも消さない。"""
        a = self.file("a.txt")
        self.start(DELETE % "a.txt")

        def ask(_):
            a.write_text("大事な追記", encoding="utf-8")
            return True

        _, out = self.talk("作業フォルダの a.txt を消して", console=self.console(ask=ask))
        self.assertEqual(a.read_text(encoding="utf-8"), "大事な追記")
        self.assertIn("ファイルが変わったので、消しませんでした", out)

    def test_broken_mark_is_kept(self):
        """印のファイルが壊れていたら、消さない側に倒す。"""
        a = self.file("a.txt")
        self.start(DELETE % "a.txt")

        def ask(_):
            return True

        c = self.console(ask=ask)
        real = c.confirm.answer

        def broken(rid, yes, who, shown):
            write_atomic(self.settings.confirm_dir / f"{rid}.shown.json", "こわれた")
            real(rid, yes, who, None)

        with mock.patch.object(c.confirm, "answer", broken):
            self.talk("作業フォルダの a.txt を消して", console=c)
        self.assertTrue(a.exists())

    def test_letter_way_still_works(self):
        """手で承認ファイルを置く前からの道は、そのまま使える。"""
        a = self.file("a.txt")
        self.start(DELETE % "a.txt")
        self.letter("20270101-090000-owner", "owner", "作業フォルダの a.txt を消して")
        self.until(lambda: (self.settings.confirm_dir / "0001.request.json").exists())
        (self.settings.confirm_dir / "0001.approved").write_text("owner", encoding="utf-8")
        self.until(lambda: not a.exists())

    def test_others_are_left_alone(self):
        """兄の手紙と、ほかの手紙で頼まれた確認には触らない。"""
        a = self.file("a.txt")
        self.start(DELETE % "a.txt", "はい。")
        self.letter("20270101-090000-muse", "muse", "作業フォルダの a.txt を消して")
        self.until(lambda: not list(self.settings.mailbox_in.glob("*.md")))
        _, out = self.talk("元気？")
        self.assertIn("ほかの手紙で頼まれた確認が 1 件", out)
        self.assertEqual(self.asked, [])
        self.assertTrue(a.exists())
        self.assertEqual([p.name for p in self.settings.confirm_dir.glob("0001.*")], ["0001.request.json"])

    def test_unanswered_is_asked_again(self):
        """聞いている間に閉じられたら何も置かず、次に開いたときに聞き直す。"""
        a = self.file("a.txt")
        self.start(DELETE % "a.txt")

        def close(_):
            raise Closed

        code, _ = self.talk("作業フォルダの a.txt を消して", console=self.console(ask=close))
        self.assertEqual(code, 1)
        self.assertEqual([p.name for p in self.settings.confirm_dir.glob("0001.*")], ["0001.request.json"])
        _, out = self.talk(answers=[True])
        self.assertIn("消すもの: workspace/a.txt", out)
        self.assertFalse(a.exists())


class HeadTest(LiveBase):
    def test_model_is_view_only(self):
        self.start()
        _, out = self.talk("/model", "/model qwen3.5-0.8b")
        self.assertIn("いまの頭: qwen3.5-4b", out)
        self.assertIn("ここでは替えられません", out)
        self.assertNotIn(("load", SMALL.model), self.host.log)

    def test_other_head_is_unloaded_first(self):
        self.host = FakeHost(loaded=[SMALL.model])
        self.start("はい。")
        self.talk("元気？")
        self.assertEqual(self.host.log[:2], [("unload", SMALL.model), ("load", QWEN.model)])

    def test_quit_unloads_when_idle(self):
        self.start()
        self.talk("/quit")
        self.assertEqual(self.host.now, [])


class GuardTest(LiveBase):
    def test_stopped_watcher(self):
        """見張りが止まっていれば、開かず、手紙も置かない。"""
        code, out = self.talk("元気？")
        self.assertEqual(code, 1)
        self.assertIn("止まっているので、話せません", out)
        self.assertEqual(list(self.settings.mailbox_in.glob("*.md")), [])

    def test_stopped_while_open(self):
        self.start()
        c = self.console()
        lines = ["元気？"]

        def read(_):
            self.halt()
            return lines.pop(0) if lines else None

        c.run(read=read)
        self.assertIn("止まっているので、送りませんでした", self.out.getvalue())
        self.assertEqual(list(self.settings.mailbox_in.glob("*.md")), [])

    def test_running_check(self):
        self.assertFalse(watcher_running(self.settings.data_dir))
        with watcher_lock(self.settings.data_dir):
            self.assertTrue(watcher_running(self.settings.data_dir))
        self.assertFalse(watcher_running(self.settings.data_dir))  # 番号は残っていても、鍵が無い
        with watcher_lock(self.settings.data_dir):  # 調べたあとも、鍵はすぐ取れる
            pass

    def test_one_console_at_a_time(self):
        with watcher_lock(self.settings.data_dir, module.LOCK_NAME, "コンソール"), \
                mock.patch.object(module.console_input, "is_keyboard", return_value=True), \
                self.assertRaisesRegex(AlreadyRunningError, "コンソール"):
            module.main(self.path)

    def test_nothing_is_created_in_a_wrong_folder(self):
        with self.assertRaises(ConfigError):
            text = self.path.read_text(encoding="utf-8").replace(str(self.path.parent), self.tmp.name + "/none")
            self.path.write_text(text, encoding="utf-8")
            module.main(self.path)
        self.assertFalse((Path(self.tmp.name) / "none").exists())

    def test_cli(self):
        """--live だけが実機の設定を使い、無ければ練習用のまま。Claude Code の中からは開けない。"""
        used = []
        with mock.patch.object(module, "main", lambda p: used.append(p) or 0), \
                mock.patch("dekimai.console.main", lambda a: used.append(a.settings) or 0), \
                mock.patch.object(cli, "_live_data_closed", return_value=False):
            cli.main(["console", "--live"])
            cli.main(["console"])
            with redirect_stderr(io.StringIO()) as err:
                self.assertEqual(cli.main(["console", "--live", "--model", "qwen3.5-0.8b"]), 2)
            self.assertIn("一緒には使えません", err.getvalue())
        with mock.patch.dict("os.environ", {"CLAUDECODE": "1"}), mock.patch.object(module, "main") as opened, \
                redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["console", "--live"]), 2)
        opened.assert_not_called()
        self.assertEqual(used, [cli.DEFAULT_SETTINGS_PATH, cli.CONSOLE_SETTINGS_PATH])


if __name__ == "__main__":
    unittest.main()

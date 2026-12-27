"""コンソールの入口のテスト。モデルも Ollama も偽物、ネットには出ない。"""

import io
import json
import os
import re
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from dataclasses import replace
from pathlib import Path
from unittest import mock

from dekimai import console as console_module
from dekimai.caller import CallerError, CallResult
from dekimai.config import ConfigError, load_model_config
from dekimai.console import (GIVE_UP_TEXT, Console, Screen, describe_delete, live_folder, measure, prepare, wrap)
from dekimai.console_metrics import Metrics, parse_free_percent, parse_swap_mb, report
from dekimai.memory import parse_memo
from dekimai.ollama import HostError, Loaded, OllamaHost, same_model
from dekimai.tasks import TaskState
from tests.test_console_input import Terminal

REPO = Path(__file__).resolve().parent.parent
QWEN = replace(load_model_config(REPO / "models" / "qwen3.5-4b.toml"), console_tools=True)  # 道具を渡した頭の動きを試す
SMALL = load_model_config(REPO / "models" / "qwen3.5-0.8b.toml")
TINY = load_model_config(REPO / "models" / "tinyswallow-1.5b.toml")
DELETE = 'TOOL: {"name": "delete_file", "arguments": {"path": "%s"}}'


class FakeHost:
    """載せ下ろしの記録を取る偽の Ollama。同時に 2 つ載ったら失敗にする。"""

    def __init__(self, pulled=(QWEN.model, SMALL.model), loaded=(), busy=()):
        self.pulled, self.now, self.busy, self.log = list(pulled), list(loaded), set(busy), []

    def version(self):
        return "0.0-test"

    def loaded(self):
        return [Loaded(n, 3_000_000_000) for n in self.now]

    def is_loaded(self, name):
        return name in self.now

    def is_pulled(self, name):
        return name in self.pulled

    def load(self, name, keep_alive="10m"):
        self.log.append(("load", name))
        if name not in self.now:
            self.now.append(name)
        if len(self.now) > 1:
            raise AssertionError(f"2 つ同時に載りました: {self.now}")
        return 1.5

    def request_unload(self, name, timeout=10.0):
        self.log.append(("request_unload", name))
        self.now = [n for n in self.now if n != name]

    def unload(self, name, wait=0):
        self.log.append(("unload", name))
        if name in self.busy:
            return False, 0.1
        self.now = [n for n in self.now if n != name]
        return True, 0.2

    def clear_others(self, name, wait=0):
        gone = []
        for other in [n for n in self.now if n != name]:
            if not self.unload(other)[0]:
                raise HostError(f"{other} がまだ使われています")
            gone.append(other)
        return gone


class StreamCaller:
    """返事を何文字かずつ流す偽の呼び出し器。"""

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def chat(self, messages, mode, tools=None, on_text=None, **_):
        self.calls.append([dict(m) for m in messages])
        r = self.replies.pop(0)
        if callable(r):
            r = r(messages)
        if isinstance(r, BaseException):
            if on_text:
                on_text(None)
                on_text("書きかけの")
            raise r
        if on_text:
            on_text(None)
            for i in range(0, len(r), 4):
                on_text(r[i:i + 4])
        return CallResult(text=r, finish_reason="stop", elapsed_seconds=0.1)


class ConsoleBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings = prepare(Path(self.tmp.name) / "try" / "settings.toml")
        self.work = self.settings.workspace_dir
        self.asked = []

    def console(self, *replies, answers=(), host=None, model=QWEN):
        answers = list(answers)

        def ask(question):
            self.asked.append(question)
            return answers.pop(0)

        self.host = host or FakeHost(loaded=[model.model])
        self.out = io.StringIO()
        self.caller = StreamCaller(*replies)
        return Console(self.settings, model, host=self.host, caller=self.caller, screen=Screen(self.out, live=False),
                       ask=ask, state=lambda: {"free_percent": 40, "swap_mb": 100.0, "pressure": 1})

    def text(self):
        return self.out.getvalue()

    def file(self, name, body="中身"):
        p = self.work / name
        p.write_text(body, encoding="utf-8")
        return p


class LiveFolderTest(unittest.TestCase):
    """実機のフォルダを指す設定では、何も作らず、何も読まずに断る。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.live = self.home / "dekimai-data"
        (self.live / "memory").mkdir(parents=True)
        (self.live / "memory" / "memo.md").write_text("実機のメモ\n", encoding="utf-8")
        p = mock.patch.object(console_module, "LIVE_DIRS", (self.live, self.home / "dekimai-live"))
        p.start()
        self.addCleanup(p.stop)

    def snapshot(self):
        return {str(p): p.read_bytes() for p in self.live.rglob("*") if p.is_file()}

    def write_settings(self, data_dir):
        path = self.home / "other" / "settings.toml"
        path.parent.mkdir(exist_ok=True)
        path.write_text(f'data_dir = "{data_dir}"\nmodel_config = "models/qwen3.5-4b.toml"\n', encoding="utf-8")
        return path

    def test_refuses_every_way_of_pointing_at_live(self):
        link = self.home / "link"
        link.symlink_to(self.live)
        inner = self.home / "looks-safe"
        inner.mkdir()
        (inner / "memory").symlink_to(self.live / "memory")
        file_link = self.home / "file-link"
        (file_link / "memory").mkdir(parents=True)
        (file_link / "memory" / "memo.md").symlink_to(self.live / "memory" / "memo.md")
        before = self.snapshot()
        for name, settings_path in {
            "設定ファイルが実機の中": self.live / "settings.toml",
            "データが実機": self.write_settings(self.live),
        }.items():
            with self.subTest(name), self.assertRaises(ConfigError):
                prepare(settings_path)
        for data in (self.live / "sub", link, inner, file_link, self.home / "DEKIMAI-DATA", self.home / "x" / ".." / "dekimai-data",
                     self.home / "dekimai-live"):
            with self.subTest(str(data)), self.assertRaises(ConfigError):
                prepare(self.write_settings(data))
        self.assertEqual(self.snapshot(), before)

    def test_similar_name_is_fine(self):
        self.assertIsNone(live_folder(self.home / "dekimai-data-try"))
        prepare(self.home / "dekimai-console" / "settings.toml")


class PrepareTest(ConsoleBase):
    def test_seed_memo_is_small_and_kept(self):
        memo = self.settings.memory_dir / "memo.md"
        text = memo.read_text(encoding="utf-8")
        self.assertIn("デキマイ", text)
        self.assertIn("兄は Muse", text)
        self.assertLessEqual(len(parse_memo(text)), 5)
        memo.write_text(text + "事実: 足したメモ\n", encoding="utf-8")
        prepare(Path(self.tmp.name) / "try" / "settings.toml")
        self.assertIn("足したメモ", memo.read_text(encoding="utf-8"))  # 2 回目は上書きしない

    def test_settings_point_at_the_new_folder(self):
        self.assertEqual(self.settings.data_dir, (Path(self.tmp.name) / "try").resolve())
        self.assertEqual(self.settings.morning_summary_at, "")
        self.assertEqual(self.settings.approvers, ("owner",))


class TurnTest(ConsoleBase):
    def test_five_turns_go_through_the_letter_flow_with_history(self):
        c = self.console(*[f"{i} 回目の返事です。" for i in range(1, 6)])
        for i in range(1, 6):
            self.assertIsNotNone(c.turn(f"{i} 回目の話です。どう思う？"))
        done = c.watcher.mailbox.done_letters()
        self.assertEqual([(x.id, x.sender) for x in done], [(f"c{i:06d}", "owner") for i in range(1, 6)])
        self.assertFalse(list(self.settings.mailbox_in.glob("*.md")))
        last = self.caller.calls[-1]
        self.assertIn("4 回目の返事です。", [m["content"] for m in last])
        self.assertIn("わたしの名前はデキマイ", last[0]["content"])
        self.assertIn("qwen3.5:4b", last[0]["content"])
        # もう一度開いても、会話は続きになる
        c2 = self.console("6 回目の返事です。")
        c2.turn("6 回目の話です。どう思う？")
        self.assertIn("5 回目の返事です。", [m["content"] for m in self.caller.calls[-1]])

    def test_ask_muse_is_hidden(self):
        c = self.console("分かりません。")
        c.turn("分からなければ兄に聞いて。昨日の天気は？")
        self.assertNotIn("ask_muse", self.caller.calls[0][0]["content"])
        self.assertIn("手紙が届きません", self.caller.calls[0][0]["content"])

    def test_rejection_is_shown_and_reply_marks_the_change(self):
        c = self.console("図書館は月曜が休みとメモしました。", "図書館の休みは分かりません。")
        c.turn("図書館の休みは？")
        self.assertRegex(self.text(), r"下書きを差し戻し 1/2: この返事ではメモに書けません")
        self.assertIn("■ 返事（下書きから確定。差し戻しのあと書き直した文です）\n図書館の休みは分かりません。", self.text())
        self.assertNotIn("月曜が休みです", self.text())

    def test_give_up_does_not_promise_muse(self):
        c = self.console(*["メモしました。"] * 3)
        c.turn("図書館の休みは？")
        self.assertIn("✕ 差し戻し 2 回でも通りませんでした", self.text())
        self.assertIn(GIVE_UP_TEXT, self.text())
        self.assertNotIn("兄に回します", self.text())

    def test_evidence_line_is_shown(self):
        memo = self.settings.memory_dir / "memo.md"
        memo.write_text(memo.read_text(encoding="utf-8") + "事実: 近所の図書館は月曜が休み\n", encoding="utf-8")
        n = parse_memo(memo.read_text(encoding="utf-8"))[-1].id
        c = self.console("月曜です。")
        c.turn("図書館の休みは？")
        self.assertIn(f"もとにしたメモ {n}: 事実: 近所の図書館は月曜が休み", self.text())
        self.assertIn("\n月曜です。\n", self.text())

    def test_interrupt_leaves_nothing_behind_and_next_turn_works(self):
        c = self.console(KeyboardInterrupt(), "はい、聞こえています。")
        self.assertIsNone(c.turn("長い話をして"))
        self.assertIn("止めました", self.text())
        self.assertFalse(c.watcher.tasks.by_state(TaskState.WORKING))
        self.assertFalse(c.watcher.mailbox.ready_letters())
        c.turn("聞こえる？")
        self.assertNotIn("長い話をして", json.dumps(self.caller.calls[-1], ensure_ascii=False))

    def test_model_down_is_told_and_letter_is_not_left(self):
        c = self.console(CallerError("connect", "つながりません"))
        self.assertIsNone(c.turn("聞こえる？"))
        self.assertIn("モデルを呼べませんでした", self.text())
        self.assertFalse(c.watcher.mailbox.ready_letters())

    def test_control_characters_do_not_reach_the_screen(self):
        c = self.console("画面を\x1b[2J消す\u202e。")
        c.turn("何か言って？")
        self.assertNotIn("\x1b", self.text())
        self.assertNotIn("\u202e", self.text())


class MuseOutOfReachTest(ConsoleBase):
    # 2026-12-26 に Mac のコンソールで出た文（qwen3.5:4b）
    SAID = "「来週の土曜」は具体的な日付が不明です。兄に確認させてください。いつですか？"

    def test_promise_to_ask_muse_is_sent_back_once(self):
        c = self.console(self.SAID, "来週の土曜は何月何日ですか？")
        c.turn("歯医者はいつだっけ？")
        self.assertIn("ここから兄には聞けません", self.caller.calls[1][-1]["content"])
        self.assertIn("何月何日ですか", self.text())

    def test_saying_it_twice_does_not_lose_the_answer(self):
        c = self.console(self.SAID, self.SAID)
        c.turn("歯医者はいつだっけ？")
        self.assertEqual(len(self.caller.calls), 2)
        self.assertIn("いつですか", self.text())


class ConfirmTest(ConsoleBase):
    def test_two_deletes_are_asked_one_by_one_and_follow_the_answers(self):
        for answers in ((True, True), (True, False), (False, True), (False, False)):
            with self.subTest(answers):
                a, b = self.file("a.md", "一つ目\n二行目"), self.file("b.md", "二つ目")
                self.asked.clear()
                c = self.console(DELETE % "a.md" + "\n" + DELETE % "b.md", answers=answers)
                c.turn("作業フォルダの a.md と b.md を消して")
                self.assertEqual(len(self.asked), 2)
                self.assertEqual((a.exists(), b.exists()), (not answers[0], not answers[1]))
                self.assertIn("消すもの: workspace/a.md", self.text())
                self.assertIn("中身: 一つ目", self.text())
                self.assertFalse(c.watcher.tasks.by_state(TaskState.WAITING_CONFIRM))

    def test_forgotten_delete_is_asked_and_only_y_deletes(self):
        for answer in (True, False):
            with self.subTest(answer):
                a, b = self.file("a.md"), self.file("b.md")
                self.asked.clear()
                c = self.console(DELETE % "a.md", answers=(answer, answer))
                c.turn("作業フォルダの a.md と b.md を消して")
                self.assertEqual(len(self.asked), 2)
                self.assertIn("消すもの: workspace/b.md", self.text())
                self.assertEqual((a.exists(), b.exists()), (not answer, not answer))

    def test_long_file_is_read_from_the_head_and_told(self):
        self.file("a.md", "\n".join(f"{i:03d} 行目。当番と備品のことです。" for i in range(1, 301)))
        c = self.console('TOOL: {"name": "read_file", "arguments": {"path": "a.md"}}', "当番の話です。", "どういたしまして。")
        c.turn("作業フォルダの a.md を読んで、何の話か教えて。")
        self.assertIn("→ 001 行目。", self.caller.calls[1][0]["content"])
        self.assertIn("だけを読みました）", self.text())
        c.turn("ありがとうな。")
        self.assertFalse(any("だけを読みました" in m["content"] for m in self.caller.calls[2]))

    def test_head_without_tools_gets_no_delete_from_the_harness(self):
        a = self.file("a.md")
        c = self.console("消せません。", "消せません。", answers=[True])
        c.watcher.hide_tools = {"delete_file"}
        c.turn("作業フォルダの a.md を消して")
        self.assertEqual(self.asked, [])
        self.assertTrue(a.exists())

    def test_missing_or_outside_file_is_not_asked(self):
        c = self.console(DELETE % "../settings.toml", "ありません", answers=[True])
        self.file("a.md")
        c.turn("作業フォルダの a.md の古い行を消して")
        self.assertEqual(self.asked, [])
        self.assertTrue((self.settings.data_dir / "settings.toml").exists())
        self.assertIn("作業フォルダの外です", self.text())

    def test_file_changed_while_asking_is_not_deleted(self):
        p = self.file("a.md")
        c = self.console(DELETE % "a.md")

        def ask(_):
            p.write_text("聞いている間に書き足した大事な中身", encoding="utf-8")
            return True

        c.ask = ask
        c.turn("作業フォルダの a.md を消して")
        self.assertTrue(p.exists())
        self.assertIn("聞いている間にファイルが変わった", self.text())

    def test_yes_in_the_conversation_is_not_an_approval(self):
        p = self.file("a.md")
        c = self.console(DELETE % "a.md", "分かりました。", answers=[False])
        c.turn("作業フォルダの a.md を消して")
        c.turn("y")
        self.assertTrue(p.exists())

    def test_leftover_approval_is_not_run_at_the_next_start(self):
        """y のあと、消す前に閉じられた場合。次に開いたときに黙って消さない。"""
        p = self.file("a.md")
        c = self.console(DELETE % "a.md")
        c.ask = mock.Mock(side_effect=SystemExit)
        with self.assertRaises(SystemExit):
            c.turn("作業フォルダの a.md を消して")
        (self.settings.confirm_dir / "0001.approved").write_text("owner", encoding="utf-8")
        c2 = self.console()
        self.assertEqual(c2.close_leftovers(), 1)
        self.assertTrue(p.exists())
        self.assertFalse(c2.watcher.tasks.by_state(TaskState.WAITING_CONFIRM))

    def test_describe_shows_facts_only(self):
        self.file("empty.md", "")
        (self.work / "bin.dat").write_bytes(b"\0\1\2")
        self.assertIn("中身: （空です）", describe_delete(self.settings, {"path": "empty.md"})[0])
        self.assertIn("中身: 文字のファイルではありません", describe_delete(self.settings, {"path": "bin.dat"})[0])
        self.assertIsNone(describe_delete(self.settings, {"path": "none.md"})[1])
        self.assertIsNone(describe_delete(self.settings, {})[1])


class HeadTest(ConsoleBase):
    def test_switch_unloads_before_loading_and_hides_tools(self):
        c = self.console("こんにちは。")
        c.command("/model qwen3.5-0.8b")
        self.assertEqual(self.host.log, [("unload", QWEN.model), ("load", SMALL.model)])
        self.assertEqual(self.host.now, [SMALL.model])
        self.assertIn("道具は渡していません", self.text())
        self.file("a.md")
        c.turn("作業フォルダの a.md を消して")
        system = self.caller.calls[0][0]["content"]
        self.assertNotIn("## 使える道具", system)
        self.assertIn("いまは道具を使えません", system)
        self.assertIn(SMALL.model, system)

    def test_small_head_writing_a_tool_line_does_nothing(self):
        p = self.file("a.md")
        c = self.console(DELETE % "a.md", "できませんでした。", model=SMALL)
        c.turn("作業フォルダの a.md を消して")
        self.assertTrue(p.exists())
        self.assertFalse(list(self.settings.confirm_dir.glob("*.request.json")))

    def test_not_pulled_head_shows_command_and_keeps_current(self):
        c = self.console()
        c.command("/model tinyswallow-1.5b")
        self.assertIn("docs/console-mac.md の 4", self.text())
        self.assertNotIn("ollama pull tinyswallow", self.text())  # この名前は手元で付けたもので、pull では取れない
        self.assertEqual(c.model.name, QWEN.name)
        self.assertEqual(self.host.log, [])

    def test_busy_head_blocks_the_switch(self):
        c = self.console(host=FakeHost(loaded=[QWEN.model], busy=[QWEN.model]))
        c.command("/model qwen3.5-0.8b")
        self.assertEqual(c.model.name, QWEN.name)
        self.assertEqual(self.host.now, [QWEN.model])

    def test_failed_load_goes_back(self):
        c = self.console()
        load = self.host.load
        self.host.load = lambda n, **k: (_ for _ in ()).throw(HostError("足りません")) if n == SMALL.model else load(n)
        c.command("/model qwen3.5-0.8b")
        self.assertEqual(c.model.name, QWEN.name)
        self.assertEqual(self.host.now, [QWEN.model])

    def test_other_head_loaded_by_the_watcher_is_cleared_before_a_turn(self):
        c = self.console("はい。", host=FakeHost(loaded=[SMALL.model]))
        c.turn("聞こえる？")
        self.assertEqual(self.host.now, [QWEN.model])

    def test_only_measured_heads_get_tools(self):
        allowed = {m.name for m in self.console().heads() if m.console_tools}
        self.assertEqual(allowed, {"qwen3.5-4b"})


class CommandTest(ConsoleBase):
    def test_commands_and_unknown_never_reach_the_model(self):
        c = self.console()
        for text in ("/memo", "/memo 兄", "/tools", "/model", "／ｔｏｏｌｓ", "/nazo", "/help"):
            self.assertTrue(c.command(text), text)
        self.assertFalse(c.command("/quit"))
        self.assertFalse(c.command("／ｑｕｉｔ"))
        self.assertEqual(self.caller.calls, [])
        self.assertIn("delete_file", self.text())
        self.assertNotIn("ask_muse", self.text())
        self.assertIn("/nazo というコマンドはありません", self.text())

    def test_run_records_load_turn_and_unload(self):
        c = self.console("はい、聞こえています。", host=FakeHost())
        lines = iter(["", "聞こえる？", "/quit"])
        self.assertEqual(c.run(read=lambda _: next(lines)), 0)
        self.assertEqual(self.host.now, [])
        rows = c.metrics.rows()
        self.assertEqual([r["event"] for r in rows], ["start", "load", "turn", "unload", "after_unload"])
        self.assertEqual(rows[1]["seconds"], 1.5)
        self.assertFalse(rows[1]["was_loaded"])
        self.assertTrue(rows[3]["ok"])
        self.assertEqual(rows[4]["still_loaded"], [])
        self.assertIn("下りたことを確かめました", self.text())
        table = report(rows)
        self.assertNotIn("聞こえ", table)  # 発言の中身は記録しない
        self.assertIn("空き 40%", table)

    def test_crash_still_asks_to_unload(self):
        c = self.console(RuntimeError("壊れた"), host=FakeHost())
        lines = iter(["聞こえる？"])
        with self.assertRaises(RuntimeError):
            c.run(read=lambda _: next(lines))
        self.assertEqual(self.host.log[-1], ("request_unload", QWEN.model))


class ScreenTest(unittest.TestCase):
    def test_wrap_counts_wide_characters(self):
        self.assertEqual(wrap("あいうえお", 6), ["あいう", "えお"])
        self.assertEqual(wrap("ab\n", 6), ["ab", ""])

    def test_draft_is_marked_and_erased_exactly(self):
        out = io.StringIO()
        s = Screen(out, live=True, columns=lambda: 30)
        s.draft("あ" * 25, force=True)
        self.assertEqual(out.getvalue().count("下書き|"), 3)
        out.truncate(0)
        s.line("■ 返事")
        self.assertIn("\x1b[2A\x1b[J", out.getvalue())

    def test_long_draft_uses_a_few_rows(self):
        out = io.StringIO()
        s = Screen(out, live=True, columns=lambda: 30)
        s.draft("\n".join(str(i) for i in range(50)), force=True)
        self.assertEqual(out.getvalue().count("下書き|"), Screen.DRAFT_ROWS)
        self.assertIn("49", out.getvalue())


class MetricsTest(unittest.TestCase):
    def test_parse_mac_output(self):
        self.assertEqual(parse_swap_mb("total = 3072.00M  used = 1894.25M  free = 1177.75M  (encrypted)"), 1894.2)
        self.assertEqual(parse_swap_mb("total = 3.00G  used = 1.50G  free = 1.50G"), 1536.0)
        self.assertEqual(parse_free_percent("The system has 8589934592\nSystem-wide memory free percentage: 41%\n"), 41)
        self.assertIsNone(parse_swap_mb(""))

    def test_measure_loads_cold_each_time_and_skips_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = prepare(Path(tmp) / "try" / "settings.toml")
            host, said = FakeHost(loaded=[SMALL.model]), []
            rows = measure(settings, [QWEN, TINY], host=host, state=lambda: {}, settle=0, chat=lambda m: 0.7, out=said.append)
        self.assertEqual([r["event"] for r in rows].count("load"), 2)
        self.assertEqual(host.now, [])
        self.assertTrue(any("docs/console-mac.md" in x for x in said))
        self.assertIn("最初の文字 0.7 秒", report(rows))


class FakeOllama:
    """/api と /v1 の両方を持つ、小さな偽の Ollama。"""

    def __init__(self, replies=()):
        self.now, self.requests, self.replies, self.unload_after = {}, [], list(replies), 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _json(self, data):
                body = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/api/ps":
                    if outer.unload_after:
                        outer.unload_after -= 1
                        if not outer.unload_after:
                            outer.now.clear()
                    self._json({"models": [{"name": n, "model": n, "size": 1} for n in outer.now]})
                elif self.path == "/api/tags":
                    self._json({"models": [{"name": "qwen3.5:4b"}, {"name": "qwen3.5:0.8b"}]})
                else:
                    self._json({"version": "9.9.9"})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append((self.path, body))
                if self.path == "/api/generate":
                    if body["keep_alive"] == 0:
                        outer.unload_after = 2  # すぐには消えない
                    else:
                        outer.now[body["model"]] = body["keep_alive"]
                    self._json({"done": True})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                reply = outer.replies.pop(0)
                try:
                    for i in range(0, len(reply), 3):
                        event = {"choices": [{"index": 0, "delta": {"content": reply[i:i + 3]}, "finish_reason": None}]}
                        self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                        self.wfile.flush()
                        time.sleep(0.03)
                    self.wfile.write(b"data: [DONE]\n\n")
                except OSError:
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class OllamaHostTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeOllama()
        self.addCleanup(self.fake.close)
        self.host = OllamaHost(self.fake.base + "/v1/", sleep=lambda s: None)

    def test_load_and_unload_wait_until_gone(self):
        self.host.load("qwen3.5:4b")
        self.assertEqual(self.fake.requests[0], ("/api/generate", {"stream": False, "model": "qwen3.5:4b", "keep_alive": "10m"}))
        self.assertTrue(self.host.is_loaded("qwen3.5:4b"))
        ok, _ = self.host.unload("qwen3.5:4b")
        self.assertTrue(ok)
        self.assertEqual(self.fake.requests[-1][1]["keep_alive"], 0)
        self.assertEqual(self.host.loaded(), [])

    def test_unload_of_missing_model_sends_nothing(self):
        self.assertEqual(self.host.unload("qwen3.5:4b"), (True, 0.0))
        self.assertEqual(self.fake.requests, [])

    def test_stuck_model_is_reported(self):
        self.fake.now["qwen3.5:4b"] = "10m"
        self.host.request_unload = lambda *a, **k: None
        self.assertFalse(self.host.unload("qwen3.5:4b", wait=0.05)[0])
        with self.assertRaises(HostError):
            self.host.clear_others("qwen3.5:0.8b", wait=0.05)

    def test_server_down_is_told_in_words(self):
        with self.assertRaisesRegex(HostError, "つながりません"):
            OllamaHost("http://127.0.0.1:9/v1/").loaded()

    def test_same_model(self):
        self.assertTrue(same_model("qwen3.5", "qwen3.5:latest"))
        self.assertTrue(same_model("hf.co/A/B-GGUF:Q5_K_M", "hf.co/a/b-gguf:q5_k_m"))
        self.assertFalse(same_model("qwen3.5:4b", "qwen3.5:0.8b"))


class WholeConsoleTest(unittest.TestCase):
    """偽の Ollama を相手に、本物の端末（pty）で起動から終了まで通す。"""

    def start(self, *replies):
        self.fake = FakeOllama(replies)
        self.addCleanup(self.fake.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        model = self.root / "model.toml"
        text = (REPO / "models" / "qwen3.5-4b.toml").read_text(encoding="utf-8")
        text = text.replace("console_tools = false", "console_tools = true")  # 道具を渡した頭の動きを試す
        model.write_text(text.replace("http://localhost:11434", self.fake.base), encoding="utf-8")
        t = Terminal(None, ["-m", "dekimai", "--settings", str(self.root / "try" / "settings.toml"), "console",
                            "--model", str(model)])
        self.addCleanup(t.close)
        return t

    def test_session_from_load_to_unload(self):
        t = self.start("こんにちは。デキマイです。", DELETE % "old.md")
        t.wait("を読み込みました")
        t.wait("> ")
        (self.root / "try" / "workspace" / "old.md").write_text("古い下書き", encoding="utf-8")
        t.keys("こんにちは\r")
        t.wait("下書き|")
        t.wait("■ 返事（下書きから確定。文は下書きと同じ）")
        t.wait("こんにちは。デキマイです。")
        t.wait("> ")
        t.keys("作業フォルダの old.md を消して\r")
        t.wait("下書き|")
        t.keys("y\ry\r")  # 先に打った y では消えない
        t.wait("中身: 古い下書き")
        t.wait("[y/N]")
        time.sleep(0.5)
        self.assertTrue((self.root / "try" / "workspace" / "old.md").exists())
        t.keys("y\r")
        t.wait("が承認されたので実行しました")
        self.assertFalse((self.root / "try" / "workspace" / "old.md").exists())
        t.wait("> ")
        t.keys("/quit\r")
        t.wait("下りたことを確かめました")
        t.wait("--report")
        self.assertEqual(t.proc.wait(10), 0)
        self.assertEqual(self.fake.now, {})

    def test_ctrl_c_stops_the_reply_and_the_next_one_works(self):
        t = self.start("とても長い返事を書いています。" * 60, "はい、聞こえています。")
        t.wait("> ")
        t.keys("長い話をして\r")
        t.wait("下書き|")
        t.keys("\x03")
        t.wait("止めました")
        t.wait("> ")
        t.keys("聞こえる？\r")
        t.wait("■ 返事")
        t.wait("はい、聞こえています。")
        t.wait("> ")
        t.keys("\x04")
        t.wait("下りたことを確かめました")

    def test_closed_terminal_asks_to_unload(self):
        t = self.start()
        t.wait("> ")
        t.proc.terminate()
        t.proc.wait(10)
        self.assertEqual(self.fake.requests[-1][1]["keep_alive"], 0)

    def test_second_console_on_the_same_folder_is_refused(self):
        t = self.start()
        t.wait("> ")
        t2 = Terminal(None, ["-m", "dekimai", "--settings", str(self.root / "try" / "settings.toml"), "console"])
        self.addCleanup(t2.close)
        t2.wait("もう動いています")


if __name__ == "__main__":
    unittest.main()

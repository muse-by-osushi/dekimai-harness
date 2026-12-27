"""処理するとエラーの出る手紙が来ても、見張りを止めないことのテスト。モデルは偽物、ネットには出ない。"""

import json
import os
import unittest
from dataclasses import replace
from datetime import datetime
from unittest import mock

from dekimai.caller import CallerError
from dekimai.context import as_written
from dekimai.mailbox import Mailbox
from dekimai.tasks import TaskState
from dekimai.watcher import ERROR_BACKOFF_SECONDS, ERROR_TRIES, Watcher
from tests.test_recovery import ASK, DELETE, WRITE, Killed, RecoveryBase
from tests.test_watcher import FakeCaller

FLOWER = "花屋は水曜が休みやで。メモして。作業フォルダに a.md を作って、牛乳と書いて。"
FLOWER_MEMO = 'MEMO: {"kind": "fact", "content": "花屋は水曜が休み"}\n' + WRITE


def boom(messages):
    raise RuntimeError("思わぬエラー")


class LetterErrorTest(RecoveryBase):
    def names(self, directory):
        return sorted(p.name for p in directory.glob("*.md"))

    def fail(self, w=None, times=ERROR_TRIES):
        """エラーを ``times`` 回起こす。"""
        w = w or self.watcher(FakeCaller(*[boom] * times))
        for _ in range(times):
            w.run_once()
        return w

    def put_back(self, name):
        os.replace(self.settings.mailbox_held / name, self.settings.mailbox_in / name)

    def test_error_does_not_stop_the_watcher_and_next_letter_is_answered(self):
        bad, good = self.post("図書館の休みは？"), self.post("調子はどう？")
        w = self.watcher(FakeCaller(*[boom] * ERROR_TRIES, "元気です。"))
        for n in range(1, ERROR_TRIES):
            self.assertEqual(w.run_once(), 0)
            self.assertIn("RuntimeError", w.last_error)  # 次の見回りまで間をあける
            self.assertEqual(self.names(self.settings.mailbox_in), ["0001-muse.md", "0002-muse.md"])  # 順番は変えない
            self.assertEqual(self.states(), [TaskState.STOPPED])
        self.assertEqual(w.run_once(), 1)
        self.assertIsNone(w.last_error)
        self.assertEqual(self.names(self.settings.mailbox_held), ["0001-muse.md"])
        self.assertEqual(self.names(self.settings.mailbox_done), ["0002-muse.md"])
        self.assertEqual(self.states(), [TaskState.STOPPED, TaskState.DONE])
        (told,) = self.replies_to(bad.id)
        self.assertEqual(told.to, "muse")
        for word in ("手紙 0001", "RuntimeError", "held/ の 0001-muse.md", f"{ERROR_TRIES} 回"):
            self.assertIn(word, told.body)
        self.assertNotIn("思わぬエラー", told.body)  # 詳しい中身は記録だけ
        self.assertEqual([x.body for x in self.replies_to(good.id)], ["元気です。"])

    def test_broken_character_in_the_reply(self):
        """わざと投げたエラーではなく、実際に起こせるもの: 返事の壊れた絵文字は記録に書けない。"""
        self.post("図書館の休みは？")
        self.post("調子はどう？")
        w = self.watcher(FakeCaller(*["月曜です\ud83d。"] * ERROR_TRIES, "元気です。"))
        for _ in range(ERROR_TRIES):
            w.run_once()
        self.assertEqual(self.names(self.settings.mailbox_held), ["0001-muse.md"])
        self.assertEqual(self.names(self.settings.mailbox_done), ["0002-muse.md"])

    def test_one_time_error_is_done_again(self):
        letter = self.post("調子はどう？")
        w = self.watcher(FakeCaller(boom, "元気です。"))
        w.run_once()
        self.assertEqual(w.run_once(), 1)
        self.assertEqual(self.states(), [TaskState.DONE])
        self.assertEqual([x.body for x in self.replies_to(letter.id)], ["元気です。"])
        self.assertEqual(json.loads((self.root / "failed_letters.json").read_text(encoding="utf-8")), {})

    def test_count_goes_on_after_restart(self):
        self.post("調子はどう？")
        for _ in range(ERROR_TRIES):  # ``once`` で 1 回ずつ動かしたときも同じ
            self.fail(times=1)
        self.assertEqual(self.names(self.settings.mailbox_held), ["0001-muse.md"])

    def test_model_down_is_not_counted(self):
        self.post("調子はどう？")
        down = CallerError("connect", "Ollama につながりません", retryable=True)
        w = self.watcher(FakeCaller(*[down] * (ERROR_TRIES + 2), "元気です。"))
        for _ in range(ERROR_TRIES + 2):
            w.run_once()
        self.assertEqual(w.run_once(), 1)

    def test_being_stopped_is_not_an_error(self):
        for stop in (KeyboardInterrupt, SystemExit, Killed):
            with self.subTest(stop=stop):
                self.tearDown()
                self.setUp()
                self.post("調子はどう？")
                for _ in range(ERROR_TRIES + 1):
                    with self.assertRaises(stop):
                        self.watcher(FakeCaller(mock.Mock(side_effect=stop))).run_once()
                self.assertFalse((self.root / "failed_letters.json").exists())
                self.assertEqual(self.names(self.settings.mailbox_in), ["0001-muse.md"])
                self.restart("元気です。")
                self.assertEqual(self.states(), [TaskState.DONE])

    def test_put_back_letter_uses_the_same_task(self):
        letter = self.post("調子はどう？")
        self.fail()
        self.put_back("0001-muse.md")
        self.fail(times=ERROR_TRIES - 1)  # 数え直しになる
        self.restart("元気です。")
        self.assertEqual(self.states(), [TaskState.DONE])
        self.assertEqual(self.replies_to(letter.id)[-1].body, "元気です。")

    def test_answer_from_muse(self):
        """兄の答えでエラーが続いたら、もとの手紙を書いた人に知らせる。戻せば、もとの頼みの続きになる。"""
        letter = self.post("ハルカさんとの卓球の日を教えて", sender="owner")
        self.restart(ASK)
        question = next(x for x in self.sent() if x.kind == "質問")
        self.post("5 月 3 日やで", kind="返事", reply_to=question.id)
        self.fail(times=1)
        self.assertEqual([(t.state, t.waiting_for) for t in self.all_tasks()], [(TaskState.WAITING_MUSE, question.id)])
        self.fail(times=ERROR_TRIES - 1)
        self.assertEqual(self.states(), [TaskState.STOPPED])
        told = self.replies_to(letter.id)[-1]
        self.assertEqual(told.to, "owner")
        self.assertIn(f"質問 {question.id} への答えの手紙 0002", told.body)
        self.put_back("0002-muse.md")
        w = self.restart("5 月 3 日です。")
        self.assertIn("ハルカさんとの卓球の日を教えて", w.caller.calls[0]["messages"][-1]["content"])
        self.assertEqual(self.states(), [TaskState.DONE])

    def test_memo_is_written_once_and_told(self):
        letter = self.post(FLOWER, kind="依頼")
        self.fail(self.watcher(FakeCaller(*[FLOWER_MEMO, boom] * ERROR_TRIES)))
        self.assertEqual(self.memo().count("花屋"), 1)
        self.assertEqual(self.replies_to(letter.id)[0].memo, ("事実: 花屋は水曜が休み",))
        self.put_back("0001-muse.md")
        self.restart(FLOWER_MEMO, "作りました。")
        self.assertEqual(self.memo().count("花屋"), 1)
        self.assertEqual(len(self.replies_to(letter.id, "受付")), 1)

    def test_delete_request_is_withdrawn(self):
        target = self.settings.workspace_dir / "a.md"
        target.write_text("あ", encoding="utf-8")
        letter = self.post("作業フォルダの a.md を消して。", kind="依頼")
        w = self.watcher(FakeCaller(*[DELETE % "a.md"] * ERROR_TRIES))
        with mock.patch.object(Watcher, "_ask_more_deletes", side_effect=RuntimeError):
            self.fail(w)
        self.assertEqual(len(list(self.settings.confirm_dir.glob("*.request.json"))), 1)
        self.assertEqual(w.confirm.pending(), [])
        self.assertIn("取り下げました。確認番号: 0001", self.replies_to(letter.id)[0].body)
        (self.settings.confirm_dir / "0001.approved").write_text("owner", encoding="utf-8")
        w.run_once()
        self.assertTrue(target.exists())

    def test_nothing_is_lost_when_files_cannot_be_written(self):
        """空きが無いときなど。手紙のせいではないので数えず、書けるようになったらふつうに返事をする。"""
        self.post("調子はどう？")
        w = self.watcher(FakeCaller("元気です。"))
        full = OSError(28, "No space left on device")
        with (mock.patch("dekimai.watcher.write_atomic", side_effect=full), mock.patch("dekimai.tasks.write_atomic", side_effect=full),
              mock.patch("dekimai.mailbox.write_atomic", side_effect=full)):
            for _ in range(ERROR_TRIES + 2):
                w.run_once()
                self.assertTrue(w.last_error)
        self.assertEqual(self.names(self.settings.mailbox_in), ["0001-muse.md"])
        self.assertEqual(w.run_once(), 1)

    def test_told_once_when_the_letter_cannot_be_moved(self):
        bad, good = self.post("図書館の休みは？"), self.post("調子はどう？")
        w = self.watcher(FakeCaller(*[boom] * ERROR_TRIES, "元気です。"))
        with mock.patch.object(Mailbox, "hold", side_effect=PermissionError):
            self.fail(w)
            w.run_once()
            w.run_once()
            self.assertEqual(self.names(self.settings.mailbox_in), ["0001-muse.md"])
        self.assertEqual(len(self.replies_to(bad.id)), 1)
        self.assertEqual(len(self.replies_to(good.id)), 1)  # 後ろの手紙は進む
        w.run_once()
        self.assertEqual(self.names(self.settings.mailbox_held), ["0001-muse.md"])
        self.assertEqual(len(self.replies_to(bad.id)), 1)

    def test_summary_lists_the_stopped_letter(self):
        self.settings = replace(self.settings, morning_summary_at="07:30")
        now = datetime(2027, 1, 5, 7, 31).astimezone()
        self.post("調子はどう？")
        w = self.fail(self.watcher(FakeCaller(*[boom] * ERROR_TRIES), clock=lambda: now.replace(hour=7, minute=0)))
        w.clock = lambda: now
        w.run_once()
        summary = [x for x in self.sent() if x.kind == "まとめ"]
        self.assertEqual(summary[0].body.count("調子はどう"), 1)

    def test_notice_is_not_shown_as_what_dekimai_wrote(self):
        letter = self.post("調子はどう？")
        self.fail()
        self.assertEqual(as_written(self.replies_to(letter.id)[0].body), "")

    def test_run_forever_goes_on(self):
        self.post("図書館の休みは？")
        self.post("調子はどう？")
        w = self.watcher(FakeCaller(*[boom] * ERROR_TRIES, "元気です。"))
        waits = []

        def sleep(seconds):
            waits.append(seconds)
            if len(waits) == ERROR_TRIES:
                raise KeyboardInterrupt
        with mock.patch("dekimai.watcher.time.sleep", side_effect=sleep), self.assertRaises(KeyboardInterrupt):
            w.run_forever()
        self.assertEqual(waits, [ERROR_BACKOFF_SECONDS] * (ERROR_TRIES - 1) + [self.settings.poll_interval_seconds])
        self.assertEqual(self.names(self.settings.mailbox_done), ["0002-muse.md"])


if __name__ == "__main__":
    unittest.main()

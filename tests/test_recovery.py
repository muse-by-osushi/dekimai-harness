"""処理の途中で見張りが落ちたときのテスト。モデルは偽物、ネットには出ない。"""

import unittest
from unittest import mock

from dekimai.caller import CallerError
from dekimai.tasks import TaskState, TaskTable
from dekimai.tools import get_tool
from tests import test_watcher
from tests.test_watcher import FakeCaller

ASK = 'TOOL: {"name": "ask_muse", "arguments": {"question": "ハルカさんとの卓球はいつ？"}}'
WRITE = 'TOOL: {"name": "write_file", "arguments": {"path": "a.md", "content": "牛乳"}}'
DELETE = 'TOOL: {"name": "delete_file", "arguments": {"path": "%s"}}'


class Killed(BaseException):
    """見張りが落ちた印。Ctrl+C や電源が切れたときと同じく、``except Exception`` では受けられない。"""


def die(messages):
    raise Killed


class RecoveryBase(test_watcher.WatcherTestBase):
    def all_tasks(self):
        table = TaskTable(self.settings.tasks_dir)
        return [table.get(p.name) for p in sorted(self.settings.tasks_dir.iterdir())]

    def states(self):
        return [t.state for t in self.all_tasks()]

    def kill(self, *replies):
        """新しく起動した見張りを、途中で落とす。"""
        w = self.watcher(FakeCaller(*replies))
        with self.assertRaises(Killed):
            w.run_once()
        return w

    def restart(self, *replies):
        """起動し直して 1 回見回る。"""
        w = self.watcher(FakeCaller(*replies))
        w.run_once()
        return w

    def memo(self):
        return self.memo_path.read_text(encoding="utf-8")


class KilledWhileWorkingTest(RecoveryBase):
    """落ちた後に起動し直すと、同じタスクで初めからやり直す。途中まで済んだことは二重にしない。"""

    def test_same_task_is_used(self):
        letter = self.post("調子はどう？")
        self.kill(die)
        self.kill(die)
        self.restart("元気です。")
        self.assertEqual(self.states(), [TaskState.DONE])
        self.assertEqual([x.body for x in self.replies_to(letter.id)], ["元気です。"])

    def test_killed_between_making_and_starting_the_task(self):
        self.post("調子はどう？")
        with mock.patch.object(TaskTable, "move", side_effect=Killed):
            self.kill()
        self.assertEqual(self.states(), [TaskState.RECEIVED])
        self.restart("元気です。")
        self.assertEqual(self.states(), [TaskState.DONE])

    def test_model_down_after_restart(self):
        self.post("調子はどう？")
        self.kill(die)
        self.restart(CallerError("connect", "Ollama につながりません", retryable=True))
        self.assertEqual([t.state for t in self.all_tasks()], [TaskState.STOPPED])  # 朝のまとめに出る
        self.restart("元気です。")
        self.assertEqual(self.states(), [TaskState.DONE])

    def test_answer_from_muse_goes_on_with_the_first_request(self):
        letter = self.post("ハルカさんとの卓球の日を教えて", sender="owner")
        self.restart(ASK)
        question = next(x for x in self.sent() if x.kind == "質問")
        self.post("5 月 3 日やで", kind="返事", reply_to=question.id)
        self.kill(die)
        self.kill(die)
        w = self.restart("5 月 3 日です。")
        asked = w.caller.calls[0]["messages"][-1]["content"]
        self.assertIn("ハルカさんとの卓球の日を教えて", asked)
        self.assertIn("5 月 3 日やで", asked)
        self.assertEqual(self.states(), [TaskState.DONE])
        self.assertIn("5 月 3 日", self.replies_to(letter.id)[-1].body)  # 兄の答えではなく、もとの手紙への返事

    def test_answer_from_muse_with_model_down_after_restart(self):
        self.post("ハルカさんとの卓球の日を教えて", sender="owner")
        self.restart(ASK)
        question = next(x for x in self.sent() if x.kind == "質問")
        self.post("5 月 3 日やで", kind="返事", reply_to=question.id)
        self.kill(die)
        self.restart(CallerError("connect", "Ollama につながりません", retryable=True))
        self.assertEqual([(t.state, t.waiting_for) for t in self.all_tasks()], [(TaskState.WAITING_MUSE, question.id)])
        self.restart("5 月 3 日です。")
        self.assertEqual(self.states(), [TaskState.DONE])

    def test_receipt_is_sent_once(self):
        letter = self.post("図書館の休みを調べて", kind="依頼")
        self.kill(die)
        self.restart("月曜が休みです。")
        self.assertEqual(len(self.replies_to(letter.id, "受付")), 1)

    def test_memo_in_other_words_is_not_written_twice(self):
        self.check_memo_is_written_once('MEMO: {"kind": "fact", "content": "花屋は水曜が休み"}\n')

    def test_memo_written_by_the_tool_is_not_written_twice(self):
        with mock.patch("dekimai.watcher.select_tools", side_effect=self._with_memo_tool):
            self.check_memo_is_written_once(
                'TOOL: {"name": "memo_propose", "arguments": {"kind": "fact", "content": "花屋は水曜が休み"}}\n')

    def check_memo_is_written_once(self, first):
        letter = self.post("花屋は水曜が休みやで。メモして。作業フォルダに a.md を作って、牛乳と書いて。", kind="依頼")
        self.kill(first + WRITE, die)
        self.assertIn("花屋は水曜が休み", self.memo())
        self.restart('MEMO: {"kind": "fact", "content": "水曜は花屋がお休み"}\n' + WRITE, "作りました。")
        self.assertEqual(self.memo(), test_watcher.MEMO + "事実: 水曜は花屋がお休み\n")
        self.assertEqual(self.replies_to(letter.id)[0].memo, ("事実: 水曜は花屋がお休み",))

    @staticmethod
    def _with_memo_tool(*args, **kw):
        return [get_tool("memo_propose"), get_tool("write_file")]

    def test_same_words_are_reported_as_written(self):
        letter = self.post("花屋は水曜が休みやで。メモして。作業フォルダに a.md を作って、牛乳と書いて。", kind="依頼")
        reply = 'MEMO: {"kind": "fact", "content": "花屋は水曜が休み"}\n' + WRITE
        self.kill(reply, die)
        self.restart(reply, "作りました。")
        self.assertEqual(self.memo().count("花屋"), 1)
        self.assertEqual(self.replies_to(letter.id)[0].memo, ("事実: 花屋は水曜が休み",))

    def test_memo_touched_by_the_owner_is_kept(self):
        self.post("花屋は水曜が休みやで。メモして。作業フォルダに a.md を作って、牛乳と書いて。", kind="依頼")
        self.kill('MEMO: {"kind": "fact", "content": "花屋は水曜が休み"}\n' + WRITE, die)
        self.memo_path.write_text(self.memo().replace("事実: 花屋", "[!] 事実: 花屋"), encoding="utf-8")
        self.restart('MEMO: {"kind": "fact", "content": "花屋は水曜が休み"}\n' + WRITE, "作りました。")
        self.assertEqual(self.memo().count("花屋"), 1)
        self.assertIn("[!] 事実: 花屋は水曜が休み", self.memo())

    def test_finished_memo_is_not_taken_back_later(self):
        """兄に聞く前に書いたメモは、答えの処理で落ちても外さない。"""
        self.post("花屋は水曜が休みやで。メモして。ハルカさんとの卓球の日を教えて", sender="owner")
        self.restart('MEMO: {"kind": "fact", "content": "花屋は水曜が休み"}\n' + ASK)
        question = next(x for x in self.sent() if x.kind == "質問")
        self.post("5 月 3 日やで", kind="返事", reply_to=question.id)
        self.kill(die)
        self.restart("5 月 3 日です。")
        self.assertEqual(self.memo().count("花屋"), 1)

    def test_question_already_sent_is_not_asked_again(self):
        letter = self.post("ハルカさんとの卓球の日を教えて", sender="owner")
        with mock.patch("dekimai.watcher.ToolNote", side_effect=Killed):  # 質問を置いた直後に落ちた
            self.kill(ASK)
        self.restart()  # モデルは呼ばない
        questions = [x for x in self.sent() if x.kind == "質問"]
        self.assertEqual(len(questions), 1)
        self.assertEqual([(t.state, t.waiting_for) for t in self.all_tasks()], [(TaskState.WAITING_MUSE, questions[0].id)])
        self.post("5 月 3 日やで", kind="返事", reply_to=questions[0].id)
        self.restart("5 月 3 日です。")
        self.assertEqual(self.states(), [TaskState.DONE])
        self.assertIn("5 月 3 日", self.replies_to(letter.id)[-1].body)

    def test_second_question_is_told_from_the_answered_one(self):
        self.post("ハルカさんとの卓球の日を教えて", sender="owner")
        self.restart(ASK)
        first = next(x for x in self.sent() if x.kind == "質問")
        self.post("どっちのハルカ？", kind="返事", reply_to=first.id)
        self.kill(die)  # まだ 2 つ目は聞いていない
        second = 'TOOL: {"name": "ask_muse", "arguments": {"question": "職場のハルカさんです"}}'
        with mock.patch("dekimai.watcher.ToolNote", side_effect=Killed):
            self.kill(second)
        self.restart()
        questions = [x for x in self.sent() if x.kind == "質問"]
        self.assertEqual(len(questions), 2)
        self.assertEqual([(t.state, t.waiting_for) for t in self.all_tasks()], [(TaskState.WAITING_MUSE, questions[1].id)])


class KilledAfterConfirmTest(RecoveryBase):
    """削除の確認を積んだ後に落ちても、確認は二重にならず、承認したとおりに 1 回だけ消える。"""

    def setUp(self):
        super().setUp()
        self.a = self.settings.workspace_dir / "a.md"
        self.a.write_text("あ", encoding="utf-8")
        self.letter = self.post("作業フォルダの a.md を消して。", kind="依頼")
        with mock.patch("dekimai.watcher.Watcher._ask_more_deletes", side_effect=Killed):  # 確認を積んだ直後に落ちた
            self.kill(DELETE % "a.md")

    def approve(self, request_id):
        (self.settings.confirm_dir / f"{request_id}.approved").write_text("owner", encoding="utf-8")

    def requests(self):
        return sorted(p.name for p in self.settings.confirm_dir.glob("*.request.json"))

    def test_same_request_is_used(self):
        w = self.restart(DELETE % "a.md")
        self.assertEqual(self.requests(), ["0001.request.json"])
        self.assertEqual(w.confirm.pending(), ["0001"])
        self.assertIn("0001", self.replies_to(self.letter.id)[0].body)
        self.assertTrue(self.a.exists())
        self.approve("0001")
        w.run_once()
        self.assertFalse(self.a.exists())
        self.assertEqual(self.states(), [TaskState.DONE])
        self.assertEqual(len(self.replies_to(self.letter.id, "報告")), 1)

    def test_approved_while_down(self):
        self.approve("0001")
        w = self.restart(DELETE % "a.md")
        self.assertTrue(self.a.exists())  # 返事を出してから、次の見回りで消す
        w.run_once()
        self.assertFalse(self.a.exists())
        self.assertEqual(self.requests(), ["0001.request.json"])

    def test_request_not_used_again_is_withdrawn(self):
        """書き方の違う頼みになったら、前の確認は取り下げる。承認しても、もう動かない。"""
        w = self.restart(DELETE % "./a.md")
        self.assertEqual(w.confirm.pending(), ["0002"])
        body = self.replies_to(self.letter.id)[0].body
        self.assertIn("取り下げました。確認番号: 0001", body)
        self.approve("0001")
        w.run_once()
        self.assertTrue(self.a.exists())
        self.approve("0002")
        w.run_once()
        self.assertFalse(self.a.exists())
        self.assertEqual(self.states(), [TaskState.DONE])


if __name__ == "__main__":
    unittest.main()

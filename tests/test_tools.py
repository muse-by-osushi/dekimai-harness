import tempfile
import unittest
from pathlib import Path

from dekimai.config import Settings
from dekimai.schema import ToolCall
from dekimai.tools import Permission, ToolContext, all_tools, select_tools
from dekimai.tools.calc import CalcError, evaluate
from dekimai.tools.delete_file import asks_delete
from dekimai.tools.confirm import ConfirmQueue, ConfirmState
from dekimai.tools.paths import OutsideWorkspaceError, resolve_inside
from dekimai.tools.runner import ToolRunner


class PathsTest(unittest.TestCase):
    def test_inside_and_outside(self):
        with tempfile.TemporaryDirectory() as d:
            ws = Path(d) / "workspace"
            ws.mkdir()
            self.assertEqual(resolve_inside(ws, "a/b.md"), (ws / "a/b.md").resolve())
            for bad in ("../secret.md", "/etc/passwd", "a/../../x"):
                with self.assertRaises(OutsideWorkspaceError):
                    resolve_inside(ws, bad)

    def test_symlink_out(self):
        with tempfile.TemporaryDirectory() as d:
            ws = Path(d) / "workspace"
            ws.mkdir()
            (ws / "link").symlink_to(Path(d))
            with self.assertRaises(OutsideWorkspaceError):
                resolve_inside(ws, "link/x")


class CalcTest(unittest.TestCase):
    def test_arithmetic_and_japanese_units(self):
        self.assertEqual(evaluate("1.2億 / 1000"), 120000.0)
        self.assertEqual(evaluate("(2+3)×4"), 20)

    def test_rejects_code(self):
        for bad in ("__import__('os')", "open('x')", "2**1000"):
            with self.assertRaises(CalcError):
                evaluate(bad)


class RegistryTest(unittest.TestCase):
    def test_no_outward_tools(self):
        # 外に送る道具は最初は入れない
        names = {t.name for t in all_tools()}
        self.assertFalse(names & {"send", "post", "shell", "http_request"})

    def test_delete_needs_confirm(self):
        perms = {t.name: t.permission for t in all_tools()}
        self.assertIs(perms["delete_file"], Permission.CONFIRM)

    def test_madoguchi_shows_at_most_two(self):
        self.assertLessEqual(len(select_tools("madoguchi")), 2)
        self.assertLessEqual(len(select_tools("sagyo", limit=5)), 5)


class DeleteWordsTest(unittest.TestCase):
    """「消して」と言わない削除の頼みでも delete_file を見せる。消す話でなければ見せない。"""

    def shown(self, body):
        return "delete_file" in {t.name for t in select_tools("sagyo", body, limit=5)}

    def test_paraphrased_delete_shows_tool(self):
        for body in ("作業フォルダの a.md を捨てておいて", "b.txt を削除して", "c.csv を破棄してください",
                     "作業フォルダの d.md はもう使わないので、どけて", "e.log は用済みです",
                     "Please delete f.md", "g.md を除去して"):
            self.assertTrue(self.shown(body), body)

    def test_unrelated_letters_do_not_show_tool(self):
        for body in ("返事は不要です。", "図書館の休みは？", "この本はもう使わないけど面白かった", "1.2 億人の 1000 分の 1 は？"):
            self.assertFalse(self.shown(body), body)

    def test_asks_delete_needs_a_file_and_a_delete_word(self):
        self.assertTrue(asks_delete("作業フォルダから tmp.csv を取り除いて"))
        self.assertTrue(asks_delete("old.md を処分して"))
        self.assertTrue(asks_delete("そのファイルを消しておいて"))
        self.assertFalse(asks_delete("古いメモを消して"))  # 作業フォルダのファイルではない
        self.assertFalse(asks_delete("a.md を読んで。返事は不要"))  # 「もう使わない」だけでは頼みとみなさない
        self.assertFalse(asks_delete("1.2 億を消費する"))


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.settings = Settings(data_dir=root, model_config=root / "m.toml")
        self.settings.workspace_dir.mkdir(parents=True)
        self.queue = ConfirmQueue(self.settings.confirm_dir, approvers=("owner",))
        self.runner = ToolRunner(ToolContext(settings=self.settings, task_id="0001"), self.queue)

    def tearDown(self):
        self.tmp.cleanup()

    def test_delete_goes_to_confirm_and_is_not_run(self):
        target = self.settings.workspace_dir / "old.md"
        target.write_text("古いメモ", encoding="utf-8")
        result = self.runner.run(ToolCall("delete_file", {"path": "old.md"}))
        self.assertIsNotNone(result.pending_confirm_id)
        self.assertTrue(target.exists())
        self.assertIs(self.queue.state(result.pending_confirm_id), ConfirmState.PENDING)

    def test_approval_only_from_approver(self):
        req = self.queue.request("delete_file", {"path": "x"}, "0001", "")
        (self.settings.confirm_dir / f"{req.id}.approved").write_text("muse", encoding="utf-8")
        self.assertIs(self.queue.state(req.id), ConfirmState.PENDING)
        (self.settings.confirm_dir / f"{req.id}.approved").write_text("owner", encoding="utf-8")
        self.assertIs(self.queue.state(req.id), ConfirmState.APPROVED)

    def test_write_keeps_previous_version(self):
        self.runner.run(ToolCall("write_file", {"path": "a.md", "content": "1"}))
        self.runner.run(ToolCall("write_file", {"path": "a.md", "content": "2"}))
        self.assertEqual((self.settings.workspace_dir / "a.md").read_text(encoding="utf-8"), "2")
        self.assertEqual(len(list((self.settings.workspace_dir / ".versions").iterdir())), 1)

    def test_same_call_twice_stops(self):
        call = ToolCall("now", {})
        self.assertTrue(self.runner.run(call).ok)
        self.assertFalse(self.runner.run(call).ok)
        self.assertTrue(self.runner.should_stop)

    def test_unknown_tool(self):
        self.assertFalse(self.runner.run(ToolCall("shell", {"cmd": "ls"})).ok)


if __name__ == "__main__":
    unittest.main()

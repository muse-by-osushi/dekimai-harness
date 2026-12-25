"""Claude Code のフック（.claude/hooks/guard.py）と、確かめ用を閉じる印のテスト。問題の文面は架空のもの。"""

import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from dekimai import cli

REPO = Path(__file__).resolve().parent.parent
GUARD = REPO / ".claude" / "hooks" / "guard.py"
SECRET = "架空の確かめ用の手紙です。庭の柿は何個なっていますか？"


class GuardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.repo = Path(cls.tmp.name).resolve() / "repo"
        (cls.repo / ".claude" / "hooks").mkdir(parents=True)
        shutil.copy(GUARD, cls.repo / ".claude" / "hooks" / "guard.py")
        for name, body in (("holdout", SECRET), ("cases", "本番の問題の手紙です。庭の梅は咲きましたか？")):
            (cls.repo / "eval" / name).mkdir(parents=True)
            (cls.repo / "eval" / name / "x.json").write_text(
                json.dumps({"id": "x", "steps": [{"letter": {"body": body}}]}, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def hook(self, event):
        r = subprocess.run([sys.executable, str(self.repo / ".claude/hooks/guard.py")], input=json.dumps(event),
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else {}

    def denied(self, tool, **args):
        out = self.hook({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": args, "cwd": str(self.repo)})
        return out.get("permissionDecision") == "deny"

    def test_commands_that_name_protected_places_are_denied(self):
        for command in (
            "cat eval/holdout/x.json",
            "python3 eval/run_eval.py --set holdout --save",
            "python3 eval/run_eval.py --set=all",
            "cd eval && cat hold*/x.json",
            "cat eval/h*/x.json",
            "rm -r eval/*",
            'cat eval/hold""out/x.json',
            "git show HEAD:eval/holdout/x.json",
            "python3 -c \"open('eval/holdout/x.json').read()\"",
            "env -u CLAUDECODE python3 eval/run_eval.py",
            "cat ~/local-brother/memo.md",
            "cat ~/loc*/memo.md",
            "cat ~/dekimai-data/memory/memo.md",
            "cat $HOME/dekimai-data/memory/memo.md",
            "tail -5 ~/dekimai-data/logs/watcher.err.log",
            "ls ~/dekimai-data-old",
            "cat ~/dekimai-d*/memory/memo.md",
            "cat ~/dek*/soul.md",
            "cat ../dekimai-data/memory/memo.md",
            "cd ~ && cat dekimai-data/memory/memo.md",
            "cd .. && cat dekimai*/settings.toml",
            "cd; ls dekimai-live",
            "find ~ -name 'dekimai-data*'",
            "cd ~/dekimai-live && git pull",
            "git -C ~/dekimai-live status",
            "rsync -a dekimai/ ~/dekimai-live/dekimai/",
            "python3 -c \"import pathlib;print((pathlib.Path.home()/'dekimai-data'/'memory'/'memo.md').read_text())\"",
            "python3 -c \"import os;os.listdir(os.path.join(os.environ['HOME'],'dekimai-data'))\"",
            "python3 -m dekimai --settings ~/dekimai-data/settings.toml once",
            "python3 eval/current_bridge.py prepare --from ~/local-brother --to /tmp/x",
        ):
            with self.subTest(command=command):
                self.assertTrue(self.denied("Bash", command=command))

    def test_ordinary_loop_commands_pass(self):
        for command in (
            "git status && git pull",
            "python3 -m unittest discover -s tests -t .",
            "python3 eval/run_eval.py --repeat 2 --save",
            "python3 eval/run_eval.py --repeat 2 --cases tools-001,permission-002",
            "grep -rn 片 . --exclude-dir=holdout",
            "rg -g '!eval/holdout/**' calc",
            "cat eval/cases/*.json",
            "ls -t eval/results | head -2",
            "python3 eval/run_eval.py --validate-only",
            "python3 eval/run_eval.py --context-only",
            "grep -rn dekimai-data docs README.md",
            "git commit -m 'docs: dekimai-data の説明を直す'",
            "git add dekimai tests docs && git diff --stat",
            "ls dekimai* && wc -l dekimai/*.py",
            "python3 -m dekimai --settings /tmp/dekimai-try/settings.toml init-data",
            "cd /tmp && ls",
            "git add -A && git commit -m '確かめ用は回していない' && git push origin main",
        ):
            with self.subTest(command=command):
                self.assertFalse(self.denied("Bash", command=command))

    def test_file_tools(self):
        link = self.repo / "link"
        if not link.exists():
            link.symlink_to(self.repo / "eval" / "holdout")
        live = os.path.expanduser("~/local-brother/watcher.py")
        for tool, args in (
            ("Read", {"file_path": str(self.repo / "eval/holdout/x.json")}),
            ("Read", {"file_path": "/private/tmp/wt/eval/holdout/x.json"}),  # 別の作業ツリーの写し
            ("Read", {"file_path": str(self.repo / "eval/results/new-holdout-1.json")}),
            ("Read", {"file_path": str(link / "x.json")}),
            ("Edit", {"file_path": live, "old_string": "a", "new_string": "b"}),
            ("Write", {"file_path": live, "content": ""}),
            ("Read", {"file_path": os.path.expanduser("~/dekimai-data/memory/memo.md")}),
            ("Write", {"file_path": os.path.expanduser("~/dekimai-data/mailbox/in/x.md"), "content": ""}),
            ("Edit", {"file_path": os.path.expanduser("~/dekimai-live/soul.md"), "old_string": "a", "new_string": "b"}),
            ("Grep", {"pattern": "庭", "path": "~/dekimai-data"}),
            ("Glob", {"pattern": "**/*.md", "path": os.path.expanduser("~/dekimai-live")}),
            ("Grep", {"pattern": "庭", "path": "eval/holdout"}),
            ("Grep", {"pattern": "庭", "glob": "eval/holdout/*.json"}),
            ("Glob", {"pattern": "eval/holdout/*"}),
            ("WebFetch", {"url": "https://raw.githubusercontent.com/o/r/main/eval/holdout/x.json", "prompt": ""}),
        ):
            with self.subTest(tool=tool, args=args):
                self.assertTrue(self.denied(tool, **args))
        self.assertFalse(self.denied("Read", file_path=str(self.repo / "eval/cases/x.json")))
        self.assertFalse(self.denied("Edit", file_path=str(self.repo / "progress.md"), old_string="a",
                                     new_string="eval/holdout/ は回していない"))
        self.assertFalse(self.denied("Edit", file_path=str(self.repo / "docs/letters.md"), old_string="a",
                                     new_string="手紙は `~/dekimai-data/mailbox/in/` に置く"))
        self.assertFalse(self.denied("Grep", pattern="~/dekimai-data", path=str(self.repo / "docs")))

    def test_output_with_holdout_text_is_redacted(self):
        def after(response):
            return self.hook({"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {},
                              "tool_response": response, "cwd": str(self.repo)}).get("updatedToolOutput")

        shape = {"stderr": "", "interrupted": False, "isImage": False}
        for text in (f"eval/x: {SECRET}", SECRET[5:22], json.dumps(SECRET)):
            out = after({"stdout": text, **shape})
            self.assertTrue(out["stdout"].startswith("［伏せました］"))
            self.assertEqual({k: out[k] for k in shape}, shape)
        self.assertIsNone(after({"stdout": "本番の問題の手紙です。庭の梅は咲きましたか？", **shape}))

    def test_unreadable_input_blocks(self):
        r = subprocess.run([sys.executable, str(GUARD)], input="{", capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)

    def test_settings_point_to_the_hook(self):
        settings = json.loads((REPO / ".claude" / "settings.json").read_text(encoding="utf-8"))
        for event in ("PreToolUse", "PostToolUse"):
            self.assertIn(".claude/hooks/guard.py", settings["hooks"][event][0]["hooks"][0]["command"])
        for name in ("dekimai-live", "dekimai-data", "local-brother"):
            for tool in ("Read", "Edit"):
                self.assertIn(f"{tool}(~/{name}/**)", settings["permissions"]["deny"])

    @unittest.skipIf(os.environ.get("CLAUDECODE"), "確かめ用の問題は Claude Code の中では読まない")
    def test_holdout_text_is_nowhere_else_in_the_repository(self):
        """循環が読む場所（README、テスト、progress.md など）に、確かめ用の文面が漏れていない。"""
        spec = importlib.util.spec_from_file_location("guard", GUARD)
        guard = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(guard)
        marks = guard.fingerprints(REPO)
        self.assertTrue(marks)
        files = [p for p in REPO.rglob("*") if p.suffix in {".md", ".py", ".json", ".toml"}
                 and not {"holdout", "results", ".git", "venv", ".venv"} & set(p.relative_to(REPO).parts)]
        self.assertEqual([str(p) for p in files if guard.leaks(p.read_text(encoding="utf-8"), marks)], [])


class HoldoutClosedTest(unittest.TestCase):
    """run_eval.py は、CLAUDECODE の印があるときは確かめ用を読まない。"""

    def setUp(self):
        spec = importlib.util.spec_from_file_location("run_eval_closed", REPO / "eval" / "run_eval.py")
        self.ev = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = self.ev
        spec.loader.exec_module(self.ev)

    def test_closed_inside_claude_code(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            for name in ("holdout", "all"):
                with self.assertRaises(self.ev.HoldoutClosed):
                    self.ev.load_set(name)
                with redirect_stderr(io.StringIO()) as err:
                    self.assertEqual(self.ev.main(["--set", name, "--validate-only"]), 2)
                self.assertIn("ふつうのターミナル", err.getvalue())
            with redirect_stdout(io.StringIO()):
                self.assertEqual(self.ev.main(["--validate-only"]), 0)  # 本番の問題は使える


class LiveDataClosedTest(unittest.TestCase):
    """dekimai コマンドは、CLAUDECODE の印があるときは実機のデータフォルダを使わない。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.live = self.root / "dekimai-data"
        patcher = mock.patch.object(cli, "DEFAULT_DATA_DIR", self.live)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_cli(self, claudecode, *argv):
        env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
        if claudecode:
            env["CLAUDECODE"] = "1"
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), redirect_stdout(out), redirect_stderr(err):
            return cli.main(list(argv)), err.getvalue()

    def test_live_folder_is_closed_only_inside_claude_code(self):
        live = str(self.live / "settings.toml")
        code, err = self.run_cli(True, "--settings", live, "init-data")
        self.assertEqual(code, 2)
        self.assertIn("実機のデータフォルダ", err)
        self.assertFalse(self.live.exists())  # 何も作らずに止まる
        self.assertEqual(self.run_cli(False, "--settings", live, "init-data")[0], 0)  # 持ち主と launchd は使える
        self.assertEqual(self.run_cli(True, "--settings", live, "letter", "こんにちは")[0], 2)
        self.assertEqual(list((self.live / "mailbox" / "in").iterdir()), [])

    def test_settings_elsewhere_that_point_to_the_live_folder(self):
        self.run_cli(False, "--settings", str(self.live / "settings.toml"), "init-data")
        other = self.root / "other.toml"
        shutil.copy(self.live / "settings.toml", other)  # data_dir は実機のまま
        self.assertEqual(self.run_cli(True, "--settings", str(other), "letter", "こんにちは")[0], 2)

    def test_separate_folder_works_inside_claude_code(self):
        path = str(self.root / "try" / "settings.toml")
        self.assertEqual(self.run_cli(True, "--settings", path, "init-data")[0], 0)
        self.assertEqual(self.run_cli(True, "--settings", path, "letter", "こんにちは")[0], 0)


if __name__ == "__main__":
    unittest.main()

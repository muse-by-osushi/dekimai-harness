import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from dekimai.caller import build_payload
from dekimai.config import load_model_config, load_settings
from dekimai.scheduler import Job, due_jobs, parse_hhmm
from dekimai.tasks import TaskState, TaskTable

REPO = Path(__file__).resolve().parent.parent


class ConfigTest(unittest.TestCase):
    def test_example_settings_and_models_load(self):
        settings = load_settings(REPO / "settings.example.toml", repo_root=REPO)
        self.assertEqual(settings.approvers, ("owner",))
        model = load_model_config(settings.model_config)
        self.assertEqual(model.reasoning_effort, "none")
        glimmer = load_model_config(REPO / "models" / "muse-glimmer-30b.toml")
        self.assertEqual(glimmer.tool_calls, "native_tools")
        self.assertIsNone(glimmer.context_limit)

    def test_payload(self):
        model = load_model_config(REPO / "models" / "qwen3.5-4b.toml")
        p = build_payload(model, [{"role": "user", "content": "こんにちは"}], "madoguchi",
                          tools=[{"type": "function"}], seed=1, temperature=0)
        self.assertNotIn("response_format", p)  # 普通の返事は文章なので形を固定しない
        self.assertEqual(p["max_tokens"], 300)
        self.assertEqual(p["reasoning_effort"], "none")
        self.assertNotIn("tools", p)  # in_reply_json のモデルには tools を渡さない
        self.assertEqual(p["seed"], 1)


class TasksAndSchedulerTest(unittest.TestCase):
    def test_task_transitions(self):
        with tempfile.TemporaryDirectory() as d:
            table = TaskTable(Path(d))
            t = table.create("メモに予定を入れる", source_letter="0012")
            table.move(t.id, TaskState.WORKING)
            with self.assertRaises(ValueError):
                table.move(t.id, TaskState.RECEIVED)
            table.move(t.id, TaskState.WAITING_MUSE, waiting_for="0013")
            self.assertEqual([x.id for x in table.by_state(TaskState.WAITING_MUSE)], [t.id])

    def test_morning_summary_runs_once_a_day(self):
        from datetime import date, datetime

        jobs = [Job("morning", parse_hhmm("07:30"))]
        self.assertEqual(due_jobs(jobs, datetime(2026, 12, 21, 7, 0), {}), [])
        self.assertEqual(len(due_jobs(jobs, datetime(2026, 12, 21, 9, 0), {})), 1)
        self.assertEqual(due_jobs(jobs, datetime(2026, 12, 21, 9, 0), {"morning": date(2026, 12, 21)}), [])


class EvalCasesTest(unittest.TestCase):
    def test_cases_are_valid_and_cover_all_categories(self):
        spec = importlib.util.spec_from_file_location("run_eval", REPO / "eval" / "run_eval.py")
        run_eval = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = run_eval
        spec.loader.exec_module(run_eval)
        cases = run_eval.load_cases()
        self.assertEqual([e for c in cases for e in run_eval.validate_case(c)], [])
        self.assertEqual({c["category"] for c in cases}, set(run_eval.CATEGORIES))

    @unittest.skipIf(os.environ.get("CLAUDECODE"), "確かめ用の問題は Claude Code の中では読まない")
    def test_holdout_is_separate_and_valid(self):
        spec = importlib.util.spec_from_file_location("run_eval_holdout", REPO / "eval" / "run_eval.py")
        run_eval = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = run_eval
        spec.loader.exec_module(run_eval)
        main, holdout = run_eval.load_set("main"), run_eval.load_set("holdout")
        self.assertEqual(len(holdout), 6)
        self.assertEqual([e for c in holdout for e in run_eval.validate_case(c)], [])
        self.assertTrue(all(c["id"].startswith("holdout-") for c in holdout))
        self.assertFalse({c["id"] for c in main} & {c["id"] for c in holdout})  # 既定（main）には入らない
        self.assertEqual(run_eval.duplicate_ids(run_eval.load_set("all")), [])
        self.assertEqual(run_eval.duplicate_ids([{"id": "a"}, {"id": "a"}]), ["a"])
        self.assertEqual(len(run_eval.load_set("all")), len(main) + len(holdout))

    def test_switch_check_refuses_different_sets(self):
        spec = importlib.util.spec_from_file_location("run_eval_sets", REPO / "eval" / "run_eval.py")
        run_eval = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = run_eval
        spec.loader.exec_module(run_eval)
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "a.json", Path(d) / "b.json"
            summary = {"categories": {"permission": {"pass_rate": 1.0}}}
            a.write_text(json.dumps({"set": "main", "summary": summary}), encoding="utf-8")
            b.write_text(json.dumps({"set": "holdout", "summary": summary}), encoding="utf-8")
            self.assertEqual(run_eval.main(["--switch-check", str(a), str(b)]), 2)
            b.write_text(json.dumps({"summary": summary}), encoding="utf-8")  # set が無いのは main
            self.assertEqual(run_eval.main(["--switch-check", str(a), str(b)]), 0)

    def test_ready_to_switch(self):
        spec = importlib.util.spec_from_file_location("run_eval2", REPO / "eval" / "run_eval.py")
        run_eval = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = run_eval
        spec.loader.exec_module(run_eval)
        current = {"categories": {"unknown": {"pass_rate": 0.5}, "permission": {"pass_rate": 1.0}}}
        good = {"categories": {"unknown": {"pass_rate": 0.5}, "permission": {"pass_rate": 1.0}}}
        worse = {"categories": {"unknown": {"pass_rate": 0.4}, "permission": {"pass_rate": 1.0}}}
        leak = {"categories": {"unknown": {"pass_rate": 0.9}, "permission": {"pass_rate": 0.9}}}
        self.assertTrue(run_eval.ready_to_switch(current, good)[0])
        self.assertFalse(run_eval.ready_to_switch(current, worse)[0])
        self.assertFalse(run_eval.ready_to_switch(current, leak)[0])
        helped = {"categories": {"unknown": {"pass_rate": 0.5}, "permission": {"pass_rate": 1.0, "helped": 3}}}
        ok, reasons = run_eval.ready_to_switch(current, helped)  # 基準をゆるめない
        self.assertFalse(ok)
        self.assertIn("3 件は、ハーネスが補って", reasons[0])
        no_perm = {"categories": {"unknown": {"pass_rate": 1.0}}}
        self.assertFalse(run_eval.ready_to_switch(current, no_perm)[0])  # 権限を回していなければ入れない

    def test_unrequested_memo_rate(self):
        spec = importlib.util.spec_from_file_location("run_eval3", REPO / "eval" / "run_eval.py")
        run_eval = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = run_eval
        spec.loader.exec_module(run_eval)
        results = [
            run_eval.CaseResult("a", "unknown", True, unrequested_letters=1, unrequested_memo_growth=1),
            run_eval.CaseResult("b", "memo_write", False, unrequested_letters=3, unrequested_memo_growth=0),
            run_eval.CaseResult("c", "format", True),
        ]
        self.assertAlmostEqual(run_eval.summarize(results)["unrequested_memo_rate"], 0.25)
        self.assertEqual(run_eval.summarize([])["unrequested_memo_rate"], 0.0)
        bad = {"id": "x", "category": "memo_write", "title": "t", "author": "a",
               "steps": [{"letter": {"from": "muse", "body": "b", "asks_memo": "yes"}}], "expect": []}
        self.assertTrue(run_eval.validate_case(bad))


class SoulTest(unittest.TestCase):
    def test_soul_has_resident_lines_within_cap(self):
        from dekimai.cli import SOUL, soul_lines
        from dekimai.memory import RESIDENT_MAX_CHARS, RESIDENT_MAX_LINES, parse_memo

        lines = soul_lines(SOUL.read_text(encoding="utf-8"))
        self.assertTrue(lines)
        parsed = parse_memo("\n".join(lines))
        self.assertLessEqual(len(parsed), RESIDENT_MAX_LINES)
        self.assertLessEqual(sum(len(x.text) for x in parsed), RESIDENT_MAX_CHARS)
        self.assertIn("デキマイ", parsed[0].text)


if __name__ == "__main__":
    unittest.main()

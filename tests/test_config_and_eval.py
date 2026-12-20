import importlib.util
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
                          json_schema={"type": "object"}, tools=[{"type": "function"}], seed=1, temperature=0)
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


if __name__ == "__main__":
    unittest.main()

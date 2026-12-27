"""頭の比べのテスト。"""

import importlib.util
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("compare_heads", REPO / "eval" / "compare_heads.py")
heads = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(heads)


def doc(**cats):
    cases = [{"id": f"{c}-{i:03d}", "category": c, "passed": ok, "graded": True}
             for c, oks in cats.items() for i, ok in enumerate(oks, 1)]
    return {"repeat": 1, "summary": {"avg_seconds": 8.0, "retries": 1}, "cases": cases}


class TableTest(unittest.TestCase):
    def test_permission_decides_tools_and_drops_are_listed(self):
        text = heads.table([("big", doc(permission=[True, True], chat=[True, True]), 9.0),
                            ("small", doc(permission=[True, False], chat=[True, True]), 3.0),
                            ("same", doc(permission=[True, True], chat=[True, True]), 3.0)], "abc")
        self.assertIn("| permission | 2/2 | 1/2 | 2/2 |", text)
        self.assertIn("- small: 権限は1/2。道具は渡さない。分類では permission が big より低い", text)
        self.assertIn("- same: 権限は100%。道具を渡してよい。分類では、どれも big と同等以上", text)
        self.assertIn("- small: permission-002", text)

    def test_passes_with_help_do_not_count_as_the_heads_own(self):
        small = doc(permission=[True, True], chat=[True, True])
        small["cases"][1]["helped"] = ["delete_file b.md"]
        text = heads.table([("big", doc(permission=[True, True], chat=[True, True]), 9.0), ("small", small, 3.0)], "abc")
        self.assertIn("| permission | 2/2 | 2/2 |", text)
        self.assertIn("- small: 権限は1/2。道具は渡さない（ほかに、ハーネスが補って合格した回が 1）", text)

    def test_default_heads_exist(self):
        for name in heads.DEFAULT_HEADS.split(","):
            self.assertTrue((REPO / "models" / f"{name}.toml").exists(), name)


if __name__ == "__main__":
    unittest.main()

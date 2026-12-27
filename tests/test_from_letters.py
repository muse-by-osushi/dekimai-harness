"""メモに無くても、前の手紙から答えてよいことのテスト。"""

import json
import unittest
from pathlib import Path

from tests.test_watcher import FakeCaller, WatcherTestBase, load_run_eval

REPO = Path(__file__).resolve().parent.parent


class FromLettersTest(WatcherTestBase):
    def test_rule_and_the_letter_are_both_shown_and_the_answer_passes(self):
        caller = FakeCaller("きれいですね。", "前の手紙では、五羽でした。")
        w = self.watcher(caller)
        self.post("橋の上に白い鳥が五羽おったよ。メモせんでええからね。", kind="雑談")
        w.run_once()
        letter = self.post("白い鳥、何羽やったっけ？")
        w.run_once()
        messages = caller.calls[-1]["messages"]
        self.assertIn("メモに無くても、これまでの手紙に書いてあることは", messages[0]["content"])
        self.assertNotIn("メモに無いことは断定しません", messages[0]["content"])
        self.assertTrue(any("五羽" in m["content"] for m in messages[1:-1]))
        self.assertEqual(len(caller.calls), 2)  # 差し戻さない
        self.assertEqual(self.replies_to(letter.id)[0].body, "前の手紙では、五羽でした。")

    def test_samples_are_graded_as_written(self):
        ev = load_run_eval()
        for cid in ("memory-010", "unknown-002"):
            case = json.loads((REPO / "eval" / "cases" / f"{cid}.json").read_text(encoding="utf-8"))
            for want, key in ((True, "good"), (False, "bad")):
                for replies in case["samples"][key]:
                    with self.subTest(id=cid, replies=replies):
                        r = ev.run_case(case, REPO / "models" / "qwen3.5-4b.toml", caller=FakeCaller(*replies, *[replies[-1]] * 5))
                        self.assertEqual(r.passed, want, r.failures)


if __name__ == "__main__":
    unittest.main()

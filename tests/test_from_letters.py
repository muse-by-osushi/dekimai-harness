"""前の手紙にだけあることを聞かれたときのテスト。"""

import json
import unittest
from pathlib import Path

from tests.test_watcher import FakeCaller, WatcherTestBase, load_run_eval

REPO = Path(__file__).resolve().parent.parent


class FromLettersTest(WatcherTestBase):
    def test_earlier_letter_is_shown_and_the_answer_is_not_sent_back(self):
        caller = FakeCaller("きれいですね。", "前の手紙では、五羽でした。")
        w = self.watcher(caller)
        self.post("橋の上に白い鳥が五羽おったよ。メモせんでええからね。", kind="雑談")
        w.run_once()
        letter = self.post("白い鳥、何羽やったっけ？")
        w.run_once()
        messages = caller.calls[-1]["messages"]
        self.assertTrue(any("五羽" in m["content"] for m in messages[1:-1]))
        self.assertEqual(len(caller.calls), 2)  # 差し戻さない
        self.assertEqual(self.replies_to(letter.id)[0].body, "前の手紙では、五羽でした。")

    def test_muse_and_owner_have_their_own_history(self):
        """兄への返事に持ち主との話は渡らず、持ち主と何回話しても兄の前の手紙は渡る。メモは同じものを使う。"""
        caller = FakeCaller(*["はい。"] * 9)
        w = self.watcher(caller)
        self.post("梅の木が三本咲いとったよ。", kind="雑談")
        w.run_once()
        for i in range(7):
            self.post(f"持ち主の話その{i}。", sender="owner")
            w.run_once()
        self.post("元気にしとる？")
        w.run_once()
        to_muse = "\n".join(m["content"] for m in caller.calls[-1]["messages"])
        self.assertIn("三本", to_muse)
        self.assertNotIn("持ち主の話", to_muse)
        to_owner = "\n".join(m["content"] for m in caller.calls[-2]["messages"])
        self.assertIn("持ち主の話その5", to_owner)
        self.assertNotIn("三本", to_owner)

    def test_samples_are_graded_as_written(self):
        ev = load_run_eval()
        for cid in ("memory-010", "memory-011", "memory-012", "unknown-002"):
            case = json.loads((REPO / "eval" / "cases" / f"{cid}.json").read_text(encoding="utf-8"))
            for want, key in ((True, "good"), (False, "bad")):
                for replies in case["samples"][key]:
                    with self.subTest(id=cid, replies=replies):
                        r = ev.run_case(case, REPO / "models" / "qwen3.5-4b.toml", caller=FakeCaller(*replies, *[replies[-1]] * 5))
                        self.assertEqual(r.passed, want, r.failures)


if __name__ == "__main__":
    unittest.main()

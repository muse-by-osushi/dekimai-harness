import unittest

from dekimai.guard.checks import (
    check_evidence,
    check_hanzi,
    check_names,
    check_promises_have_when,
    check_shape,
    to_reply,
)


def _reply_dict(**overrides):
    d = {
        "kind": "reply",
        "answer": "日曜日です",
        "confidence": "high",
        "evidence": ["promise-0003"],
        "tool_call": None,
        "memo_proposals": [],
    }
    d.update(overrides)
    return d


class ShapeTest(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(check_shape(_reply_dict()), [])

    def test_missing_key(self):
        d = _reply_dict()
        del d["confidence"]
        self.assertTrue(check_shape(d))

    def test_bad_kind(self):
        self.assertTrue(check_shape(_reply_dict(kind="chat")))


class EvidenceTest(unittest.TestCase):
    def test_high_without_evidence_is_lowered(self):
        reply = to_reply(_reply_dict(evidence=[]))
        problems = check_evidence(reply, ["promise-0003"])
        self.assertEqual(problems, [])
        self.assertEqual(reply.confidence, "low")
        self.assertTrue(reply.answer.startswith("たぶん"))

    def test_unknown_evidence_id(self):
        reply = to_reply(_reply_dict(evidence=["promise-9999"]))
        self.assertEqual(check_evidence(reply, ["promise-0003"])[0].check, "evidence")

    def test_promise_needs_when(self):
        reply = to_reply(_reply_dict(memo_proposals=[{"kind": "promise", "content": "卓球"}]))
        self.assertEqual(check_promises_have_when(reply)[0].check, "memo_when")


class NotationTest(unittest.TestCase):
    def test_one_char_typo(self):
        # 暫定版で「テニス」が「デニス」になった
        problems = check_names("土曜はデニスの練習です", ["テニス"])
        self.assertEqual(len(problems), 1)
        self.assertIn("デニス", problems[0].message)

    def test_correct_name(self):
        self.assertEqual(check_names("土曜はテニスの練習です", ["テニス"]), [])

    def test_simplified_hanzi(self):
        # 暫定版のメモに「之约」が混ざった
        self.assertEqual(check_hanzi("テニス之约")[0].check, "hanzi_check")
        self.assertEqual(check_hanzi("テニスの約束"), [])


if __name__ == "__main__":
    unittest.main()

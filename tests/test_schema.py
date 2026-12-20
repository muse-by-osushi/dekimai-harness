import unittest

from dekimai.guard.repair import RepairingLoader
from dekimai.schema import parse_reply


class ParseReplyTest(unittest.TestCase):
    def test_plain_text_only(self):
        r = parse_reply("受け取りました。やります。")
        self.assertEqual(r.text, "受け取りました。やります。")
        self.assertEqual((r.memo_proposals, r.tool_calls, r.read_urls, r.errors), ([], [], [], []))

    def test_text_with_evidence_and_directives(self):
        raw = (
            "日曜日です [m12]。\n"
            'MEMO: {"kind": "fact", "content": "コートは屋外"}\n'
            'TOOL: {"name": "calc", "arguments": {"expression": "1+1"}}'
        )
        r = parse_reply(raw)
        self.assertEqual(r.text, "日曜日です [m12]。")
        self.assertEqual(r.evidence, ["m12"])
        self.assertEqual(r.memo_proposals[0].content, "コートは屋外")
        self.assertEqual(r.tool_calls[0].name, "calc")

    def test_read_line(self):
        r = parse_reply("READ: https://example.com/a")
        self.assertEqual(r.read_urls, ["https://example.com/a"])
        self.assertTrue(parse_reply("READ: ページを読みます").errors)

    def test_fullwidth_colon_and_quotes_are_repaired(self):
        loader = RepairingLoader(["fullwidth_quotes", "trailing_comma"])
        r = parse_reply("MEMO：{\u201ckind\u201d: \u201cfact\u201d, \u201ccontent\u201d: \u201c図書館は月曜休み\u201d,}", loader)
        self.assertEqual(r.memo_proposals[0].content, "図書館は月曜休み")
        self.assertEqual(loader.applied, ["fullwidth_quotes", "trailing_comma"])

    def test_broken_directive_is_counted(self):
        r = parse_reply("TOOL: calc 1+1")
        self.assertEqual(len(r.errors), 1)
        self.assertEqual(r.errors[0].directive, "TOOL")


if __name__ == "__main__":
    unittest.main()

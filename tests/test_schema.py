import time
import unittest

from dekimai.guard.repair import RepairingLoader
from dekimai.schema import find_evidence, parse_reply, strip_evidence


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


class StripEvidenceTest(unittest.TestCase):
    def test_removed_so_that_the_sentence_still_reads(self):
        for text, want in (
            ("日曜日です [m12]。", "日曜日です。"),
            ("1月10日 [m3] です。", "1月10日です。"),
            ("火曜です [m3][m5]。", "火曜です。"),
            ("火曜です [m3, m5]。", "火曜です。"),
            ("火曜です［m3］。", "火曜です。"),
            ("火曜です（根拠: [m3]、[m5]）。", "火曜です。"),
            ("[m3] によると、火曜です。", "メモによると、火曜です。"),
            ("メモの [m3] によると、火曜です。", "メモによると、火曜です。"),
            ("根拠は [m3] と [m5] です。", "根拠はメモです。"),
            ("- [m3] 図書館は月曜\n- [m4] パン屋は火曜", "- 図書館は月曜\n- パン屋は火曜"),
            ("`a[m3]` と書きます [m4]。", "`a[m3]` と書きます。"),
            ("（メモに書きました: [m3] 事実: 花屋は水曜が休み）", "（メモに書きました: 事実: 花屋は水曜が休み）"),
            ("番号の無い文です。", "番号の無い文です。"),
            ("[m3]", ""),
        ):
            self.assertEqual(strip_evidence(text), want)

    def test_long_repeats_do_not_hang(self):
        start = time.monotonic()
        self.assertEqual(strip_evidence("火曜です" + " [m3]" * 500 + "。"), "火曜です。")
        self.assertLess(time.monotonic() - start, 1.0)

    def test_grouped_numbers_are_all_checked(self):
        self.assertEqual(find_evidence("火曜です [m3, m5]。水曜です [m7]。"), ["m3", "m5", "m7"])


if __name__ == "__main__":
    unittest.main()

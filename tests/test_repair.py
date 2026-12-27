import unittest

from dekimai.guard.repair import RepairingLoader, repair_json


class RepairTest(unittest.TestCase):
    def test_valid_json_is_left_alone(self):
        r = repair_json('{"a": 1}', ["fullwidth_quotes"])
        self.assertEqual(r.parsed, {"a": 1})
        self.assertEqual(r.applied, [])

    def test_fullwidth_quotes(self):
        # 暫定版で起きた壊れ方: 引用符が全角になる
        r = repair_json("{\u201ckind\u201d: \u201creply\u201d}", ["fullwidth_quotes"])
        self.assertEqual(r.parsed, {"kind": "reply"})
        self.assertEqual(r.applied, ["fullwidth_quotes"])

    def test_prose_and_fence_and_trailing_comma(self):
        text = '返事です。\n```json\n{"answer": "日曜日です", "evidence": ["promise-0003",],}\n```\nどうぞ'
        r = repair_json(text, ["fullwidth_quotes", "strip_prose", "trailing_comma"])
        self.assertEqual(r.parsed, {"answer": "日曜日です", "evidence": ["promise-0003"]})
        self.assertEqual(r.applied, ["strip_prose", "trailing_comma"])

    def test_check_names_are_skipped(self):
        r = repair_json('{"a": 1,}', ["name_dictionary", "trailing_comma"])
        self.assertEqual(r.parsed, {"a": 1})

    def test_gives_up(self):
        r = repair_json("まったく JSON ではない", ["fullwidth_quotes", "trailing_comma"])
        self.assertIsNone(r.parsed)
        self.assertIsNotNone(r.error)

    def test_unwritable_characters_are_replaced(self):
        got = RepairingLoader([])(r'{"name": "x", "arguments": {"path": "a\u0000.md", "list": ["\ud83d", "\ud83d\ude00"]}}')
        self.assertEqual(got["arguments"], {"path": "a\ufffd.md", "list": ["\ufffd", "\U0001f600"]})  # 絵文字はそのまま


if __name__ == "__main__":
    unittest.main()


class FencedDirectivesTest(unittest.TestCase):
    def test_tool_in_code_fence_becomes_tool_line(self):
        from dekimai.guard.repair import fenced_directives
        from dekimai.schema import parse_reply

        raw = ('作業フォルダに書きます。\n\n```json\n{\n  "TOOL": {\n    "name": "write_file",\n'
               '    "arguments": {"path": "shopping.md", "content": "牛乳"}\n  }\n}\n```')
        text, applied = fenced_directives(raw)
        self.assertEqual(applied, ["fenced_directives"])
        reply = parse_reply(text)
        self.assertEqual(reply.tool_calls[0].name, "write_file")
        self.assertEqual(reply.tool_calls[0].arguments["content"], "牛乳")
        self.assertEqual(reply.text, "作業フォルダに書きます。")

    def test_memo_and_bare_json_line(self):
        from dekimai.guard.repair import fenced_directives
        from dekimai.schema import parse_reply

        raw = '覚えます。\n```json\n{"kind": "fact", "content": "図書館は月曜休み"}\n```\n{"name": "now", "arguments": {}}'
        reply = parse_reply(fenced_directives(raw)[0])
        self.assertEqual(reply.memo_proposals[0].content, "図書館は月曜休み")
        self.assertEqual(reply.tool_calls[0].name, "now")

    def test_other_code_is_left_alone(self):
        from dekimai.guard.repair import fenced_directives

        raw = "例です。\n```json\n{\"a\": 1}\n```\n```\nprint('x')\n```"
        self.assertEqual(fenced_directives(raw), (raw, []))


class CallDirectivesTest(unittest.TestCase):
    TOOLS = {"calc": ["expression"], "ask_muse": ["question"], "now": []}

    def convert(self, raw):
        from dekimai.guard.repair import call_directives

        return call_directives(raw, self.TOOLS)

    def test_keyword_call_becomes_tool_line_and_leaves_text(self):
        text, applied = self.convert('計算します。calc(expression="120000000 / 1000")')
        self.assertEqual(applied, ["call_directives"])
        self.assertEqual(text, '計算します。\nTOOL: {"name": "calc", "arguments": {"expression": "120000000 / 1000"}}')

    def test_unquoted_expression_and_tool_prefix(self):
        text, _ = self.convert("TOOL: calc(expression=120000000 / 1000)")
        self.assertEqual(text, 'TOOL: {"name": "calc", "arguments": {"expression": "120000000 / 1000"}}')

    def test_positional_fullwidth_and_backticks(self):
        text, _ = self.convert("兄に聞きます。`ask_muse(“いつですか（日付）”)`")
        self.assertEqual(text, '兄に聞きます。\nTOOL: {"name": "ask_muse", "arguments": {"question": "いつですか（日付）"}}')
        text, _ = self.convert("calc（expression＝「3*4」）")
        self.assertIn('"expression": "3*4"', text)
        text, _ = self.convert('ask_muse(question="「海」の日はいつ？")')
        self.assertIn('"question": "「海」の日はいつ？"', text)

    def test_leaves_other_text_alone(self):
        for raw in ("right now(ish) ok", "calc(1, 2)", "acalc(x=1)", "計算（あとで）します", "now (笑)"):
            self.assertEqual(self.convert(raw), (raw, []), raw)


class WrappedDirectiveTest(unittest.TestCase):
    def test_whole_line_is_unwrapped(self):
        from dekimai.guard.repair import fenced_directives

        body = '{"kind": "fact", "content": "歯医者"}'
        for line in (f"`MEMO: {body}`", f"- `MEMO: {body}`  ", f"**MEMO:** {body}", f"`MEMO:` `{body}`", f"- MEMO: {body}"):
            self.assertEqual(fenced_directives(f"メモします。\n{line}\nいつですか？"),
                             (f"メモします。\nMEMO: {body}\nいつですか？", ["fenced_directives"]), line)
        self.assertEqual(fenced_directives("`READ: https://example.com/a`")[0], "READ: https://example.com/a")

    def test_plain_and_inline_are_left(self):
        from dekimai.guard.repair import fenced_directives

        for raw in ('MEMO: {"kind": "fact", "content": "歯医者"}', '`MEMO: {"kind": "fact"}` の形で書きます', "MEMO: の行"):
            self.assertEqual(fenced_directives(raw), (raw, []), raw)


class BareExpressionTest(unittest.TestCase):
    def test_reads_expression_and_drops_mental_answer(self):
        from dekimai.guard.repair import bare_expression

        self.assertEqual(bare_expression("14 ÷ 35 * 100"), "14 ÷ 35 * 100")
        self.assertEqual(bare_expression("2400 - (2400 * 0.15) = 2000"), "2400 - (2400 * 0.15)")
        self.assertEqual(bare_expression("2400 × 15% = 360"), "2400 × 15/100")

    def test_exponent_is_not_cut_in_the_middle(self):
        # 2026-12-26 の評価の実際の返事。前は「8 / 1000」だけを計算して 0.008 になっていた
        from dekimai.guard.repair import bare_expression
        from dekimai.tools.calc import evaluate

        self.assertEqual(evaluate(bare_expression("1.2e8 / 1000 = 120000")), 120000)
        self.assertEqual(evaluate(bare_expression("計算 3E+2 * 2")), 600)
        self.assertEqual(bare_expression("calc 14 ÷ 35"), "14 ÷ 35")
        self.assertEqual(bare_expression("14 / 35km"), "14 / 35")
        for text in ("1.2 × 10^8 / 1000", "10 ^ 8 / 1000", "a1 + 2", "x2 * 3"):
            self.assertIsNone(bare_expression(text), text)

    def test_no_expression(self):
        from dekimai.guard.repair import bare_expression

        for text in ("分かりません", "約 40.0% です", "2027-01-10 です", "12 人です"):
            self.assertIsNone(bare_expression(text), text)

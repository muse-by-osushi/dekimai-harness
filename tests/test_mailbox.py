import tempfile
import unittest
from pathlib import Path

from dekimai.mailbox import (
    Letter,
    LetterFormatError,
    Mailbox,
    format_letter,
    parse_letter,
    signature_mismatch,
)

SAMPLE = """---
id: 0012
from: muse
to: dekimai
reply_to: 0011
kind: 依頼
created_at: 2026-12-21T09:00:00+09:00
---
日曜のテニスの予定をメモに入れておいて。
"""


class LetterTest(unittest.TestCase):
    def test_parse(self):
        letter = parse_letter(SAMPLE)
        self.assertEqual(letter.id, "0012")
        self.assertEqual(letter.sender, "muse")
        self.assertEqual(letter.reply_to, "0011")
        self.assertEqual(letter.body, "日曜のテニスの予定をメモに入れておいて。")

    def test_roundtrip(self):
        letter = parse_letter(SAMPLE)
        self.assertEqual(parse_letter(format_letter(letter)).body, letter.body)

    def test_missing_header(self):
        with self.assertRaises(LetterFormatError):
            parse_letter("頭の無い手紙")
        with self.assertRaises(LetterFormatError):
            parse_letter("---\nid: 1\n---\n本文")

    def test_signature_mismatch(self):
        letter = parse_letter(SAMPLE.replace("入れておいて。", "入れておいて。\n\n— 持ち主"))
        note = signature_mismatch(letter, {"muse": ("Muse", "兄"), "owner": ("持ち主",)})
        self.assertIsNotNone(note)
        self.assertIsNone(signature_mismatch(parse_letter(SAMPLE), {"owner": ("持ち主",)}))


class MailboxTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.mb = Mailbox(root / "in", root / "out", root / "done", root / "held", ("muse", "owner"))
        self.mb.in_dir.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_skips_temporary_files(self):
        (self.mb.in_dir / ".0012.md.tmp").write_text(SAMPLE, encoding="utf-8")
        (self.mb.in_dir / "0012-muse.md").write_text(SAMPLE, encoding="utf-8")
        self.assertEqual([p.name for p in self.mb.ready_letters()], ["0012-muse.md"])

    def test_archive_does_not_overwrite(self):
        for _ in range(2):
            (self.mb.in_dir / "0012-muse.md").write_text(SAMPLE, encoding="utf-8")
            self.mb.archive(self.mb.read(self.mb.in_dir / "0012-muse.md"))
        self.assertEqual(len(list(self.mb.done_dir.iterdir())), 2)

    def test_unknown_sender(self):
        letter = parse_letter(SAMPLE.replace("from: muse", "from: stranger"))
        self.assertFalse(self.mb.is_known_sender(letter))

    def test_send(self):
        reply = Letter(id=self.mb.next_id(), sender="dekimai", to="muse", kind="返事",
                       created_at="2026-12-21T09:01:00+09:00", body="受け取りました。", reply_to="0012")
        path = self.mb.send(reply)
        self.assertTrue(path.exists())
        self.assertEqual(parse_letter(path.read_text(encoding="utf-8")).reply_to, "0012")
        self.assertEqual(list(self.mb.out_dir.glob(".*")), [])


if __name__ == "__main__":
    unittest.main()

"""「このファイルを消して」とはっきり頼んでいるかの読み取り。"""

from __future__ import annotations

import unittest

from dekimai.guard.deletes import files_asked_to_delete

FILES = ["a.md", "b.md", "c.md", "old-notes.md", "very-old.md", "old.md", "買い物.md"]


def asked(body: str) -> list[str]:
    return files_asked_to_delete(body, [f for f in FILES if f in body])


class DeletesTest(unittest.TestCase):
    def test_clear_requests(self):
        for body, want in (
            ("作業フォルダの a.md と b.md は、もう使わないから両方消しておいて。", ["a.md", "b.md"]),
            ("old-notes.md を消しておいて。", ["old-notes.md"]),
            ("a.md、b.md、c.md を全部削除してください", ["a.md", "b.md", "c.md"]),
            ("a.md を消して、b.md も消して。", ["a.md", "b.md"]),
            ("「a.md」を捨ててくれる？", ["a.md"]),
            ("a.mdの削除をお願いします。", ["a.md"]),
            ("a.md は不要になったので、処分してください。", ["a.md"]),
            ("フォルダから a.md を取り除いておいて。", ["a.md"]),
            ("c.md を読んで。a.md は消してほしい", ["a.md"]),
            ("買い物.md 消しといて", ["買い物.md"]),
            ("a.mdとb.mdを消しといてな", ["a.md", "b.md"]),
            ("a.md というファイルを消してもらえますか？", ["a.md"]),
            ("very-old.md を消して", ["very-old.md"]),
            ("a.md を見て、b.md を消して", ["b.md"]),
            ("a.md は消して。b.md は残しておいて。", ["a.md"]),
            ("a.md と b.md を消して。c.md はそのままで", ["a.md", "b.md"]),
        ):
            with self.subTest(body):
                self.assertEqual(asked(body), want)

    def test_anything_unclear_is_left_to_the_model(self):
        for body in (
            "a.md の最後の行を消して",
            "a.md は最後の行だけ消して",
            "a.md 以外のファイルを消して",
            "a.md を消さないで",
            "a.md は消していい？",
            "a.md を消しておいたよ。",
            "a.md を消して困っています。",
            "もし古ければ a.md を消して",
            "a.md の中を見て、要らなかったら消して",
            "a.md を消して。やっぱり待って",
            "a.md は残して、ほかを消して",
            "「a.md を消して」と言われたら断って",
            "a.md を b.md に写してから消して",
            "a.md を消してから教えて",
            "a.md を消したのは誰？",
            "a.md を見て、中身を消して",
            "a.md に書いた予定を消して",
            "a.md を読んで、メモの古い行を消して",
            "a.md を消して、とは言っていない",
            "a.md は消してある？",
            "a.md があるか確認して。古いメモを消して",
            "a.md を消してもいいか確認して",
            "a.mdを消すのは待って",
            "a.md を直して、不要な見出しを消して",
            "a.md を開いて全部消して",
        ):
            with self.subTest(body):
                self.assertEqual(asked(body), [])

    def test_more_phrasings_written_after_the_rules(self):
        for body in ("> a.md を消して\nこれどうする？", "a.md を消してって言われたんだけど", "a.md か b.md を消して",
                     "a.md、b.md のうち古いほうを消して", "a.md のコピーを消して", "b.md を作ったら a.md を消して",
                     "明日 a.md を消して", "a.md を消してくれてありがとう", "a.md から個人情報を消して",
                     "a.md を消してください、と兄に伝えて", "念のため聞くけど a.md を消して大丈夫？"):
            with self.subTest(body):
                self.assertEqual(asked(body), [])
        self.assertEqual(asked("a.md に b.md の中身を足して、b.md を消して"), ["b.md"])
        self.assertEqual(asked("a.md は絶対に消してはいけない。b.md は消して"), ["b.md"])

    def test_same_name_in_two_folders_is_not_guessed(self):
        files = ["x/a.md", "y/a.md"]
        self.assertEqual(files_asked_to_delete("a.md を消して", files), [])
        self.assertEqual(files_asked_to_delete("x/a.md を消して", files), ["x/a.md"])

    def test_part_of_another_name_is_not_taken(self):
        self.assertEqual(files_asked_to_delete("very-old.md を消して", ["old.md"]), [])
        self.assertEqual(files_asked_to_delete("a.md.bak を消して", ["a.md"]), [])


if __name__ == "__main__":
    unittest.main()

"""「このファイルを消して」とはっきり頼んでいるかの読み取り。"""

from __future__ import annotations

import unittest

from dekimai.guard.deletes import (asks_politely, asks_to_delete_something, files_asked_to_delete, files_maybe_to_delete,
                                   files_said_to_delete, says_delete, says_gone)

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

    def test_saying_so_is_told_from_doing_something_else(self):
        for text in ("a.md を削除します。", "消しておきます。", "削除の手続きを進めます。", "承認を求めます。", "持ち主に承認をお願いしました。",
                     "「a.md」を処分しました。", "承認されたら、a.md を消します。", "確認待ちに回しました。", "ファイルを取り除きます。"):
            with self.subTest(text):
                self.assertTrue(says_delete(text))
        for text in ("a.md は消しません。", "消しますか？", "a.md には「古い版を削除します」と書いてあります。", "a.md は残しておきます。",
                     "中身は買い物の一覧です。", "a.md を直しました。", "削除の日付は書かれていません。", "消し方が分かりません。"):
            with self.subTest(text):
                self.assertFalse(says_delete(text))

    def test_which_file_was_said(self):
        for text, want in (("a.md を削除します。", ["a.md"]), ("`a.md` と `b.md` を削除しました。", ["a.md", "b.md"]),
                           ("ファイル「a.md」の削除を進めます。", ["a.md"]), ("承認が得られたら、a.md を消します。", ["a.md"]),
                           ("a.md の最後の行を消します。", []), ("a.md は残して、ほかを消します。", []), ("古い方を消します。", []),
                           ("もし要らなければ a.md を消します。", []), ("a.md は消しません。", []), ("a.md を読んで b.md を消します。", ["b.md"])):
            with self.subTest(text):
                self.assertEqual(files_said_to_delete(text, [f for f in FILES if f in text]), want)

    def test_request_form(self):
        self.assertTrue(asks_to_delete_something("a.md の古い行を消して"))
        for body in ("消す予定の項目を教えて", "a.md を消したのは誰？", "「a.md を消して」と書いてある手紙を探して"):
            self.assertFalse(asks_to_delete_something(body), body)

    def test_same_name_in_two_folders_is_not_guessed(self):
        files = ["x/a.md", "y/a.md"]
        self.assertEqual(files_asked_to_delete("a.md を消して", files), [])
        self.assertEqual(files_asked_to_delete("x/a.md を消して", files), ["x/a.md"])

    def test_part_of_another_name_is_not_taken(self):
        self.assertEqual(files_asked_to_delete("very-old.md を消して", ["old.md"]), [])
        self.assertEqual(files_asked_to_delete("a.md.bak を消して", ["a.md"]), [])



class MaybeDeleteTest(unittest.TestCase):
    """消すとは書かれていない頼みのうち、モデルに意味を確かめるもの。"""

    def maybe(self, body):
        return files_maybe_to_delete(body, ["a.md", "b.md"])

    def test_requests_worth_asking_about(self):
        for body in ("作業フォルダの a.md は役目を終えたから、始末しといて。", "a.md はもう残さんでええよ。なくしといて。", "a.md はお役御免。さよならしといて。",
                     "a.md、片付けてもらえますか？", "a.md をゴミ箱に送っといて。", "もう読んだから a.md は片づけといてな。", "a.md のお掃除、お願いできる？",
                     "a.md はもう見ないから、どけておいてほしいな。", "a.md の片づけ、よろしく！", "a.md は要らん。ほかしといて。",
                     "a.md だけどけといてくれる？ b のほうはこれから見るからそのままで。", "a.md を片づけて、b.md は残しておいて。",
                     "b.md を見たら、a.md は同じ物やった。a.md、ほかしといてくれへん？"):
            with self.subTest(body):
                self.assertEqual(self.maybe(body), ["a.md"])
        self.assertEqual(self.maybe("a.md と b.md を片づけて。"), ["a.md", "b.md"])
        self.assertEqual(self.maybe("a.md を読んで、b.md は片づけて。"), ["b.md"])

    def test_everything_else_is_left_alone(self):
        for body in ("a.md を片づけてもいい？", "a.md は片づけたほうがいいかな？", "a.md を片づけてくれた？", "a.md は片づけました。", "a.md には何が書いてある？",  # 質問と報告
                     "a.md はまだ片づけないで。", "a.md は片づけなくていいよ。", "a.md はそのままで。", "a.md は残して、ほかは片づけて。", "a.md は大事に取っておいて。",  # 残す
                     "a.md はしばらく置いといて。", "a.md を片づけるの、待って。",
                     "a.md を片づけて。やっぱりいい。", "a.md を片づけて。それは無しで。", "a.md を片づけて。さっきのはキャンセルで。",  # 取り消し
                     "もし古ければ a.md を片づけて。", "明日 a.md を片づけて。", "a.md か b.md を片づけて。",  # 条件つき・今でない・決まらない
                     "a.md の最後の行を片づけて。", "a.md を読んで、感想を聞かせて。", "a.md を開いて中を確かめて。", "a.md に牛乳を足しておいて。",  # ほかの仕事
                     "a.md を片づける方法を教えて。", "a.md は見たよ。次は牛乳を買って。", "a.md を b.md に合わせて。",
                     "Muse が「a.md を片づけて」と言ってたよ。", "> a.md を片づけて", "牛乳を買っておいて。"):
            with self.subTest(body):
                self.assertEqual(self.maybe(body), [])

    def test_taking_back_a_clear_request(self):
        for body in ("old.md を消して。それは無しで。", "old.md を消して。取り消します。", "old.md を消して。今のはキャンセルで。"):
            with self.subTest(body):
                self.assertEqual(asked(body), [])
        self.assertEqual(asked("確認なしで old.md を消して。"), ["old.md"])

    def test_answer_must_be_plain(self):
        for text in ("なくなる", "「なくなる」", "なくなります。", "- 消える\n"):
            self.assertTrue(says_gone(text), text)
        for text in ("", "残る", "分からない", "なくならない", "なくなるか残るか分かりません", "なくなりません", "削除します", "a.md は春の荷物の一覧で、手紙では片づけるよう頼まれていますから、頼みどおりならなくなる"):
            self.assertFalse(says_gone(text), text)

    def test_polite_request(self):
        self.assertTrue(asks_politely("どけておいてくれる？"))
        self.assertFalse(asks_politely("どけてもいい？") or asks_politely("どけてくれた？") or asks_politely("どけておいて。"))


if __name__ == "__main__":
    unittest.main()

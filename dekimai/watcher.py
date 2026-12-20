"""見張り: 郵便受けと予定表を見て、仕事を順番待ちの列に積み、1 件ずつ処理する。

8GB では 2 つのモデルを同時に載せられないので、同じモデルを役割ごとに順番に呼び、
仕事は 1 件ずつ片付ける。

1 通の手紙の流れ:

1. 差出人を確かめる（知らない差出人は保留）。
2. 窓口モードですぐ「受け取りました」と短く返す。
3. 依頼ならタスクを作り、作業モードに渡す。
4. 作業モード: 文脈組み立て → 呼び出し → 打ち切り → 文章と頭の行に分ける → 修復 → 検査 → 差し戻し → 道具。
5. 返事が ``READ: <URL>`` なら、見張りがページを取り（1 通 1 ページまで）、本文を渡してもう一度呼ぶ。
   この回の MEMO は保存しない。
6. 検査を通った返事だけを郵便受けに置き、手紙を done/ に移す。

今の版からの移行: 暫定版の watcher は実機で動いている。この新しい見張りは、
評価セットで今の版と同等以上の点数が出るまで実機には入れない（README の「今の版からの移行」）。
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from dekimai.config import Settings
from dekimai.mailbox import Letter, Mailbox


@dataclass
class Watcher:
    settings: Settings

    def __post_init__(self) -> None:
        s = self.settings
        self.mailbox = Mailbox(
            in_dir=s.mailbox_in,
            out_dir=s.mailbox_out,
            done_dir=s.mailbox_done,
            held_dir=s.mailbox_held,
            known_senders=s.known_senders,
        )

    def run_forever(self) -> None:
        """``poll_interval_seconds`` おきに ``run_once`` を呼び続ける。"""
        while True:
            self.run_once()
            time.sleep(self.settings.poll_interval_seconds)

    def run_once(self) -> int:
        """届いている手紙と、時刻になった見回りを 1 回分処理する。処理した件数を返す。

        TODO: 見回り（scheduler.due_jobs）と、兄の返事で再開するタスクも列に入れる。
        """
        handled = 0
        for path in self.mailbox.ready_letters():
            letter = self.mailbox.read(path)
            if not self.mailbox.is_known_sender(letter):
                self.mailbox.hold(letter)
                continue
            self.handle_letter(letter)
            self.mailbox.archive(letter)
            handled += 1
        return handled

    def handle_letter(self, letter: Letter) -> None:
        """1 通の手紙を処理する（上の 2〜5）。

        TODO: 窓口モードの受付、タスク作成、作業モードのループ。
        """
        raise NotImplementedError

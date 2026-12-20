"""記憶: 人物、約束、事実、教わったことを項目と日時つきで持つ。

暫定版の「memo.md に何でも追記」をやめ、種類ごとの小さな記録に分け、
1 行ずつ番号を振って根拠（evidence）として引けるようにする。

置き場所（データフォルダの memory/ の下）::

    self.md         自分の名前、兄、持ち主との関係。兄の確認つきでのみ変更（読み取り専用）
    people.json     人物と呼び方。兄の確認つき
    promises.json   約束: 何を、いつ、誰と、どの手紙で決まったか。自動（検査あり）
    facts.json      教わった事実と出典の手紙番号。自動（検査あり）
    lessons.md      兄に注意されたこと・教わったやり方。兄の手紙からのみ
    done.json       日付が過ぎた約束の置き場（文脈には入れない。消さない）
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

from dekimai.mailbox import write_atomic
from dekimai.schema import MemoProposal

# 種類ごとの番号の頭とファイル名
KIND_PREFIX = {"person": "person", "promise": "promise", "fact": "fact", "lesson": "lesson"}
JSON_FILES = {"person": "people.json", "promise": "promises.json", "fact": "facts.json"}
NEEDS_MUSE_CONFIRM = {"person"}
"""兄の確認が無いと保存しない種類。"""

CORE_LIMIT_CHARS = 1200
"""いつも文脈に入れる核の文字数の上限（Letta の記憶ブロックに倣う）。"""

_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


@dataclass
class MemoryItem:
    id: str
    """``promise-0003`` のような番号。根拠として引く。"""
    kind: str
    content: str
    when: str | None = None
    who: str | None = None
    source_letter: str | None = None
    created_at: str | None = None

    def render(self) -> str:
        """文脈に入れるときの 1 行。"""
        parts = [self.content]
        if self.when:
            parts.append(f"（いつ: {self.when}）")
        if self.who:
            parts.append(f"（誰と: {self.who}）")
        return " ".join(parts)


@dataclass
class ProposalResult:
    saved: bool
    message: str
    item: MemoryItem | None = None
    needs_muse: bool = False
    """兄の確認待ちにしたか。"""


class MemoryStore:
    """記憶フォルダを扱う。"""

    def __init__(self, directory: Path, name_dictionary: tuple[str, ...] = ()) -> None:
        self.directory = directory
        self.name_dictionary = name_dictionary

    # ---- 読み出し ----
    def load(self, kind: str) -> list[MemoryItem]:
        """種類ごとの JSON を読む。無ければ空。"""
        path = self.directory / JSON_FILES[kind]
        if not path.exists():
            return []
        return [MemoryItem(**row) for row in json.loads(path.read_text(encoding="utf-8"))]

    def all_items(self) -> list[MemoryItem]:
        return [item for kind in JSON_FILES for item in self.load(kind)]

    def ids(self) -> list[str]:
        """根拠として引ける番号の一覧。"""
        return [item.id for item in self.all_items()]

    def core(self, today: date | None = None, days_ahead: int = 7) -> str:
        """いつも入れる核: self.md と期限の近い約束。``CORE_LIMIT_CHARS`` で切る。

        TODO: 期限の近い約束の選び方と、上限を超えたときの削り方を決める。
        """
        raise NotImplementedError

    def search(self, query: str, limit: int = 10) -> list[MemoryItem]:
        """手紙の言葉で関係する行を引く（言葉の一致）。

        8GB で検索用の別モデルを載せるのは重いので、まずは言葉の一致で引く。
        TODO: 日本語の区切り方（今は 2 文字ずつの重なりで数える予定）。
        """
        raise NotImplementedError

    # ---- 書き込み ----
    def propose(self, proposal: MemoProposal, source_letter: str | None) -> ProposalResult:
        """提案を検査して保存する。

        検査: 日付の形（年月日）、約束の「いつ」、表記、重複。
        TODO: 表記の検査（guard.checks）と重複の検査をつなぐ。
        """
        if proposal.kind not in KIND_PREFIX:
            return ProposalResult(False, f"種類 {proposal.kind} は使えません")
        if proposal.kind == "promise" and not proposal.when:
            return ProposalResult(False, "約束には日時が必要です。「いつですか」と聞き返してください")
        if proposal.when and not _DATE_RE.search(proposal.when):
            return ProposalResult(False, "日時は 2026-12-27 のような年月日の形で書いてください")
        if proposal.kind in NEEDS_MUSE_CONFIRM:
            return ProposalResult(False, "人物のメモは兄の確認が要ります", needs_muse=True)
        if proposal.kind == "lesson":
            return ProposalResult(False, "教わったことは兄の手紙からのみ書きます")
        raise NotImplementedError("保存の処理はこれから")

    def archive_past_promises(self, today: date) -> int:
        """日付が過ぎた約束を done.json に移す（消さない）。移した件数を返す。"""
        raise NotImplementedError

    def _save(self, kind: str, items: list[MemoryItem]) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        write_atomic(
            self.directory / JSON_FILES[kind],
            json.dumps([asdict(i) for i in items], ensure_ascii=False, indent=2),
        )

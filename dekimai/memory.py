"""記憶: memo.md を 1 行 1 メモで持ち、3 段（常駐・普通・一時）で選んで渡す。

暫定版の memo.md はそのまま使える。新しいのは行の頭の印だけ。

- ``[!]`` 常駐。毎回必ず渡す。名前、兄との関係、約束のような、自己認識の芯（SOUL）
- 印なし 普通。手紙と関係あるもの、新しいものから渡す
- ``[~]`` 一時。空きがあるときだけ渡す

選ぶ順番:

1. ``[!]`` を全部（上限 12 行・800 字。超えたら古い方から落とす）
2. 今の手紙と文字が重なる普通の行（日本語なので 2 文字組で見る。多くの行にある組は軽く数える）
3. 新しい普通の行
4. ``[~]`` は最後

渡すときは元のメモの並びに戻す。弟が読む順番が毎回変わらないようにするため。

``select_memo(メモ全文, 今の手紙)`` は暫定版の watcher の ``read_memo()`` と差し替えられる形にしてある。
どの行に ``[!]`` を付けるかは持ち主が決める。覚える前の審査（兄が候補を通す形）は将来の課題。

関西弁のような「家の言葉」はメモには書かない。会話の履歴から毎回にじみ出るもので、
メモの 3 段のどれにも当たらない。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from dekimai.guard.checks import check_hanzi, check_names
from dekimai.mailbox import write_atomic
from dekimai.schema import DATE_RE, EXAMPLE_CONTENTS, MemoProposal

RESIDENT_MARK = "[!]"
TEMPORARY_MARK = "[~]"
RESIDENT_MAX_LINES = 12
RESIDENT_MAX_CHARS = 800
DEFAULT_MAX_LINES = 30
"""全体で渡す行数の上限（例。評価セットで決める）。"""
DEFAULT_MAX_CHARS = 2000
"""全体で渡す文字数の上限（例。評価セットで決める）。"""

ALREADY_IN_MEMO = "同じメモがもうあります"
"""重複で保存しなかったときの文。頼まれた中身はメモにある。"""


class Tier(str, Enum):
    RESIDENT = "常駐"
    NORMAL = "普通"
    TEMPORARY = "一時"


@dataclass(frozen=True)
class MemoLine:
    line_no: int
    """memo.md の中の行番号（1 から）。根拠の番号 ``m<行番号>`` に使う。"""
    raw: str
    """ファイルに書かれたままの行。"""
    tier: Tier
    text: str
    """印を外した中身。"""

    @property
    def id(self) -> str:
        return f"m{self.line_no}"


def parse_memo(memo_text: str) -> list[MemoLine]:
    """memo.md を行ごとに読む。空行は飛ばす。"""
    lines: list[MemoLine] = []
    for i, raw in enumerate(memo_text.splitlines(), start=1):
        s = raw.strip()
        if not s:
            continue
        if s.startswith(RESIDENT_MARK):
            lines.append(MemoLine(i, raw, Tier.RESIDENT, s[len(RESIDENT_MARK):].strip()))
        elif s.startswith(TEMPORARY_MARK):
            lines.append(MemoLine(i, raw, Tier.TEMPORARY, s[len(TEMPORARY_MARK):].strip()))
        else:
            lines.append(MemoLine(i, raw, Tier.NORMAL, s))
    return lines


def bigrams(text: str) -> set[str]:
    """2 文字組の集合。空白と記号は外して数える。"""
    chars = [ch for ch in unicodedata.normalize("NFKC", text).lower() if ch.isalnum()]
    return {a + b for a, b in zip(chars, chars[1:])}


def overlap_scores(lines: list[MemoLine], query: str, corpus: list[MemoLine] | None = None) -> dict[int, float]:
    """行ごとに、問い（手紙など）との 2 文字組の重なりの点数を返す（行番号 → 点数）。

    重なった 2 文字組 1 つにつき ``1 / その 2 文字組を含む行の数`` を足す。
    「さん」「いつ」のように多くの行にある組は軽く、「映画」のように 1 行にしか無い組は重く数える。
    重なりが 1 つでもあれば点数は 0 より大きいので、「重なる行」の範囲は単純な重なりと同じ。
    重さを変えるのは、上限で全部渡せないときの順番だけ。
    """
    corpus = corpus if corpus is not None else lines
    query_grams = bigrams(query)
    grams_by_line = {x.line_no: bigrams(x.text) for x in corpus}
    df: dict[str, int] = {}
    for grams in grams_by_line.values():
        for g in grams & query_grams:
            df[g] = df.get(g, 0) + 1
    scores: dict[int, float] = {}
    for x in lines:
        grams = grams_by_line.get(x.line_no, bigrams(x.text))
        scores[x.line_no] = sum(1.0 / df.get(g, 1) for g in grams & query_grams)
    return scores


def _fits(selected: list[MemoLine], line: MemoLine, max_lines: int, max_chars: int) -> bool:
    return len(selected) + 1 <= max_lines and sum(len(x.raw) for x in selected) + len(line.raw) <= max_chars


def select_memo_lines(
    memo_text: str,
    letter_text: str,
    max_lines: int = DEFAULT_MAX_LINES,
    max_chars: int = DEFAULT_MAX_CHARS,
) -> list[MemoLine]:
    """渡す行を選び、元の並びで返す。"""
    lines = parse_memo(memo_text)

    # 1. 常駐: 上限を超えたら古い方（上の行）から落とす
    resident = [x for x in lines if x.tier is Tier.RESIDENT]
    while resident and (
        len(resident) > RESIDENT_MAX_LINES or sum(len(x.text) for x in resident) > RESIDENT_MAX_CHARS
    ):
        resident.pop(0)
    selected: list[MemoLine] = list(resident)

    normal = [x for x in lines if x.tier is Tier.NORMAL]

    # 2. 手紙と重なる普通の行（重なりの点数が高い順、同じなら新しい順）
    scores = overlap_scores(normal, letter_text, corpus=lines)
    related = [x for x in sorted(normal, key=lambda x: (-scores[x.line_no], -x.line_no)) if scores[x.line_no] > 0]
    # 3. 新しい普通の行
    newer = sorted(normal, key=lambda x: -x.line_no)
    # 4. 一時（新しい順）
    temporary = sorted((x for x in lines if x.tier is Tier.TEMPORARY), key=lambda x: -x.line_no)

    for candidate in [*related, *newer, *temporary]:
        if candidate in selected:
            continue
        if _fits(selected, candidate, max_lines, max_chars):
            selected.append(candidate)

    return sorted(selected, key=lambda x: x.line_no)


def select_memo(memo_text: str, letter_text: str) -> str:
    """暫定版の watcher の ``read_memo()`` と差し替える形。選んだ行を元の並びで返す。"""
    return "\n".join(x.raw for x in select_memo_lines(memo_text, letter_text))


def _normalize(text: str) -> str:
    s = text.strip()
    for mark in (RESIDENT_MARK, TEMPORARY_MARK):
        if s.startswith(mark):
            s = s[len(mark):]
    s = unicodedata.normalize("NFKC", s)
    return re.sub(r"[\s。、.,!！?？]", "", s)


def is_duplicate(memo_text: str, new_line: str) -> bool:
    """同じメモがもうあるか。印・空白・句読点の違いは同じとみなす。

    「覚えるべきか」の審査ではなく、機械的に止められる重複だけを止める。
    """
    target = _normalize(new_line)
    return any(_normalize(x.raw) == target for x in parse_memo(memo_text))


KIND_LABELS = {"person": "人物", "promise": "約束", "fact": "事実", "lesson": "教わったこと"}


def format_proposal(p: MemoProposal) -> str:
    """提案を memo.md の 1 行にする（印なし＝普通の行として足す）。"""
    extras = []
    if p.when:
        extras.append(f"いつ: {p.when}")
    if p.who:
        extras.append(f"誰と: {p.who}")
    tail = f"（{'、'.join(extras)}）" if extras else ""
    return f"{KIND_LABELS.get(p.kind, p.kind)}: {p.content}{tail}"


_SAVED_RE = re.compile(rf"({'|'.join(KIND_LABELS.values())}): (.+)", re.S)
_TAIL_RE = re.compile(r"(.+)（(?:いつ: (.+?)(?:、誰と: (.+))?|誰と: (.+))）", re.S)


def parse_saved(line: str) -> MemoProposal | None:
    """``format_proposal`` の逆。書いたメモの 1 行を、もとの提案に戻す。きっちり戻せなければ None。"""
    m = _SAVED_RE.fullmatch(line)
    if not m:
        return None
    kind = next(k for k, label in KIND_LABELS.items() if label == m[1])
    tail = _TAIL_RE.fullmatch(m[2])
    if tail and (tail[2] is None or DATE_RE.search(tail[2])):  # 日付の無い「（いつ: 未定）」は、中身の一部
        proposal = MemoProposal(kind=kind, content=tail[1], when=tail[2], who=tail[3] or tail[4])
    else:
        proposal = MemoProposal(kind=kind, content=m[2])
    return proposal if format_proposal(proposal) == line else None


@dataclass
class ProposalResult:
    saved: bool
    message: str
    line: str | None = None
    line_id: str | None = None
    """書いた行の番号（``m3`` の形）。"""


class MemoryStore:
    """データフォルダの memory/memo.md を扱う。"""

    def __init__(self, directory: Path, name_dictionary: tuple[str, ...] = ()) -> None:
        self.directory = directory
        self.name_dictionary = name_dictionary

    @property
    def path(self) -> Path:
        return self.directory / "memo.md"

    def text(self) -> str:
        return self.path.read_text(encoding="utf-8") if self.path.exists() else ""

    def ids(self) -> list[str]:
        """根拠として引ける番号の一覧。"""
        return [x.id for x in parse_memo(self.text())]

    def select(self, letter_text: str, max_lines: int = DEFAULT_MAX_LINES, max_chars: int = DEFAULT_MAX_CHARS) -> list[MemoLine]:
        return select_memo_lines(self.text(), letter_text, max_lines, max_chars)

    def search(self, query: str, limit: int = 10) -> list[MemoLine]:
        """言葉（2 文字組の重なり）で行を探す。"""
        lines = parse_memo(self.text())
        scores = overlap_scores(lines, query)
        hits = [x for x in sorted(lines, key=lambda x: (-scores[x.line_no], -x.line_no)) if scores[x.line_no] > 0]
        return hits[:limit]

    def propose(self, proposal: MemoProposal, read_happened: bool = False) -> ProposalResult:
        """提案を検査し、通れば普通の行として memo.md の末尾に足す。

        検査: ページを読んだ回ではないか、約束の日時、日付の形、例の写しでないか、表記、重複。
        ``[!]`` や ``[~]`` はデキマイからは付けない（持ち主と兄が付ける）。
        """
        if read_happened:
            return ProposalResult(False, "ページを読んだ回はメモに保存しません")
        if proposal.kind not in KIND_LABELS:
            return ProposalResult(False, f"種類 {proposal.kind} は使えません")
        if proposal.kind == "promise" and not proposal.when:
            return ProposalResult(False, "約束には日時が必要です。「いつですか」と聞き返してください")
        if proposal.when and not DATE_RE.search(proposal.when):
            # 日付の例は書かない（この文は会話の履歴に残り、例の日付が写される）
            return ProposalResult(False, "日時は数字の年-月-日の形で書いてください")
        if proposal.content in EXAMPLE_CONTENTS:
            return ProposalResult(False, "中身が例のままです")
        line = format_proposal(proposal)
        problems = check_names(line, self.name_dictionary) + check_hanzi(line)
        if problems:
            return ProposalResult(False, problems[0].message)
        current = self.text()
        if is_duplicate(current, line):
            return ProposalResult(False, ALREADY_IN_MEMO)
        new_text = (current.rstrip("\n") + "\n" if current.strip() else "") + line + "\n"
        write_atomic(self.path, new_text)
        return ProposalResult(True, "メモに書きました", line=line, line_id=parse_memo(new_text)[-1].id)

    def take_back(self, lines: list[str]) -> list[str]:
        """途中で終わった処理が書いた行を外す（やり直しで、言い回しの違う同じメモが 2 行にならないように）。

        書いたときのままの行だけを、1 つにつき 1 行外す。持ち主や兄が直した行や、印を付けた行は残す。外した行を返す。
        """
        rows = self.text().split("\n")
        taken = []
        for line in lines:
            if line in rows:
                del rows[len(rows) - 1 - rows[::-1].index(line)]
                taken.append(line)
        if taken:
            write_atomic(self.path, "\n".join(rows))
        return taken

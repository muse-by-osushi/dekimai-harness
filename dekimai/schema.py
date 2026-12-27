"""デキマイの返事の形。

4B のモデルに毎回 JSON で返事をさせると、形式崩れが失敗の大半を占める恐れがある。
そこで、**普通の返事は文章のまま**にし、構造が要るものだけを決まった頭の行で書かせる。

- ``MEMO: {...}``  メモへの書き込みの提案（JSON 1 行）。暫定版の「MEMO:」を引き継ぐ
- ``TOOL: {...}``  道具の呼び出し（JSON 1 行）
- ``READ: <URL>``  ページを読む（読む手）

メモの番号（memo.md の行番号）は見せず、書かせない。``[m12]`` のように書いてきたら、送るときに消す（``strip_evidence``）。

例::

    分かりました。
    MEMO: {"kind": "fact", "content": "テニスのコートは屋外"}

確信度の自己申告はやめた（4B の自己申告は当てにならないため）。
どのメモの行に基づく答えかは、ハーネスが探して記録する（``guard.support``）。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

MEMO_KINDS: tuple[str, ...] = ("person", "promise", "fact", "lesson")
EXAMPLE_CONTENTS: tuple[str, ...] = ("何を", "覚えること")
"""決まり（prompts/）と差し戻しの文の、MEMO の行の例に使っている content の穴埋め。写されたら差し戻す。"""
EXAMPLE_WHOS: tuple[str, ...] = ("誰と", "誰", "名前", "相手")
"""who の穴埋め。前の決まりの例の「誰と」が、そのままメモに残っていた。who は無くてもよいので、写されたら外す。"""
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
DIRECTIVES: tuple[str, ...] = ("MEMO", "TOOL", "READ")


@dataclass
class ToolCall:
    """道具の呼び出し。"""

    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass
class MemoProposal:
    """記憶への書き込みの提案。保存するかはハーネスが検査してから決める。"""

    kind: str
    """``person`` / ``promise`` / ``fact`` / ``lesson`` のどれか。"""
    content: str
    when: str | None = None
    """約束なら必須（年月日）。空なら「いつですか」と聞き返させる。"""
    who: str | None = None

    def __post_init__(self) -> None:
        self.content = self.content.strip()
        if isinstance(self.who, str) and self.who.strip() in ("", *EXAMPLE_WHOS):
            self.who = None


def memo_directive(p: MemoProposal) -> str:
    """提案を、デキマイが書く ``MEMO:`` の行の形にする。"""
    fields = {"kind": p.kind, "content": p.content, "when": p.when, "who": p.who}
    return "MEMO: " + json.dumps({k: v for k, v in fields.items() if v}, ensure_ascii=False)


@dataclass
class DirectiveError:
    """頭の行が読めなかったもの。形式崩れとして数え、差し戻しに使う。"""

    directive: str
    line: str
    message: str


@dataclass
class Reply:
    """1 回の返事を読んだ結果。"""

    text: str
    """兄に返す文章（頭の行を除いたもの）。"""
    evidence: list[str] = field(default_factory=list)
    """文章の中の ``[番号]``。"""
    memo_proposals: list[MemoProposal] = field(default_factory=list)
    tool_calls: list[ToolCall] = field(default_factory=list)
    read_urls: list[str] = field(default_factory=list)
    errors: list[DirectiveError] = field(default_factory=list)
    """読めなかった頭の行。"""
    raw_directives: dict[str, list[str]] = field(default_factory=dict)
    """頭の行の中身（修復前）。記録用。"""


_DIRECTIVE_RE = re.compile(r"^\s*(MEMO|TOOL|READ)\s*[:：]\s*(.*)$")
_CITE = r"[\[［]\s*m\d+(?:\s*[,、，・]\s*m\d+)*\s*[\]］]"
"""根拠の番号。``[m3]`` のほか、``[m3, m5]`` のようにまとめた書き方と全角の角括弧も読む。"""
_EVIDENCE_RE = re.compile(_CITE)
_CITES_RE = re.compile(rf"{_CITE}(?:[ \t]*(?:[、,，とや][ \t]*)?{_CITE})*")
_ONE = r"\[m0\]"
"""並んだ番号は、消す前に 1 つの印にまとめる（同じ番号が延々と続く返事でも、探すのに時間をかけないため）。"""
_CODE_RE = re.compile(r"(```.*?```|`[^`\n]*`)", re.S)

_PARTICLE = (r"(?=に(?:よ|書|あ|は|も|、|記|残)|の(?!で|ど)|を|は(?!い)|が(?!ん)|も(?:、|あ)|から(?:、|わ|分|読)"
             r"|より、|で(?:す|し|は|も|、)|と(?:、|あ|書|い))")
"""番号を名詞のように使っているとき（「[m3] によると」「根拠は [m3] です」）に、後ろに続く言葉。"""
_STRIP_RULES: tuple[tuple[re.Pattern[str], str], ...] = tuple((re.compile(p, re.M), r) for p, r in (
    # 「（[m3]）」「（根拠: [m3]）」は括弧ごと消す
    (rf"[ \t]*[（(][ \t]*(?:根拠|出典|参照|メモ)?(?:の?番号)?[ \t]*[:：]?[ \t]*{_ONE}[ \t]*[）)]", ""),
    # 「メモの [m3] によると」→「メモによると」
    (rf"[ \t]*の[ \t]*{_ONE}[ \t]*{_PARTICLE}", ""),
    # 「[m3] によると」「根拠は [m3] です」→ 番号を「メモ」に置き換える
    (rf"(^|[。！？!?「、はがをに])[ \t]*{_ONE}[ \t]*{_PARTICLE}", r"\1メモ"),
    # 「メモに書きました: [m3] 事実: …」は、コロンの後ろの空白を残して消す
    (rf"([:：][ \t]*){_ONE}[ \t]*(?=[^\s。、）)])", r"\1"),
    # 箇条書きの頭の番号は、印の後ろの空白を残して消す
    (rf"(^[ \t]*(?:[-*・]|\d+[.)])[ \t]+){_ONE}[ \t]*", r"\1"),
    (rf"[ \t]*{_ONE}[ \t]*", ""),
))


def split_reply(raw: str) -> tuple[str, dict[str, list[str]]]:
    """生の出力を、文章と頭の行に分ける。全角コロンも受け付ける。"""
    text_lines: list[str] = []
    directives: dict[str, list[str]] = {d: [] for d in DIRECTIVES}
    for line in raw.splitlines():
        m = _DIRECTIVE_RE.match(line)
        if m:
            directives[m.group(1)].append(m.group(2).strip())
        else:
            text_lines.append(line)
    return "\n".join(text_lines).strip(), directives


def find_evidence(text: str) -> list[str]:
    """文章に書かれた根拠の番号（``m3`` の形）を、出てくる順に返す。"""
    return [n for cite in _EVIDENCE_RE.findall(text) for n in re.findall(r"m\d+", cite)]


def strip_evidence(text: str) -> str:
    """根拠の番号を、送る文から消す。コード（`` ` `` で囲んだ所）の中は変えない。

    番号を名詞のように使った文は、消すと読めなくなるので「メモ」に置き換える（「[m3] によると」→「メモによると」）。
    """
    if not _EVIDENCE_RE.search(text):
        return text
    parts = _CODE_RE.split(text)
    for i in range(0, len(parts), 2):  # 奇数番目はコード
        parts[i] = _CITES_RE.sub("[m0]", parts[i])
        for pattern, repl in _STRIP_RULES:
            parts[i] = pattern.sub(repl, parts[i])
    return "".join(parts).strip()


def parse_reply(raw: str, json_loader: Any = None) -> Reply:
    """生の出力を読む。

    ``json_loader`` は MEMO / TOOL の中身（文字列）を dict にする関数。
    省略時は ``json.loads``。修復つきで読みたいときは ``guard.repair`` を使う関数を渡す。
    """
    load = json_loader or json.loads
    text, directives = split_reply(raw)
    reply = Reply(text=text, raw_directives=directives)
    reply.evidence = find_evidence(text)

    for body in directives["MEMO"]:
        obj = _load(load, body)
        if not isinstance(obj, dict) or obj.get("kind") not in MEMO_KINDS or not obj.get("content"):
            reply.errors.append(DirectiveError("MEMO", body, "MEMO には kind（person/promise/fact/lesson）と content が必要です"))
            continue
        reply.memo_proposals.append(
            MemoProposal(kind=obj["kind"], content=str(obj["content"]), when=obj.get("when"), who=obj.get("who"))
        )
    for body in directives["TOOL"]:
        obj = _load(load, body)
        if not isinstance(obj, dict) or not isinstance(obj.get("name"), str):
            reply.errors.append(DirectiveError("TOOL", body, 'TOOL は {"name": 道具の名前, "arguments": {...}} の形です'))
            continue
        args = obj.get("arguments") or {}
        if not isinstance(args, dict):
            reply.errors.append(DirectiveError("TOOL", body, "arguments は {...} の形です"))
            continue
        reply.tool_calls.append(ToolCall(name=obj["name"], arguments=args))
    for body in directives["READ"]:
        url = body.strip().strip("<>")
        if not re.match(r"^https?://\S+$", url):
            reply.errors.append(DirectiveError("READ", body, "READ の後には http:// か https:// で始まる URL を 1 つだけ書きます"))
            continue
        reply.read_urls.append(url)
    return reply


def _load(load: Any, body: str) -> Any:
    try:
        return load(body)
    except (ValueError, TypeError):
        return None


# OpenAI 形式の tools を話すモデル（native_tools）は、TOOL 行ではなく API の tools を使う。
TOOL_CALL_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"name": {"type": "string"}, "arguments": {"type": "object"}},
    "required": ["name", "arguments"],
}

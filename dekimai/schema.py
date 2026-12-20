"""デキマイの返事の形。

4B のモデルに毎回 JSON で返事をさせると、形式崩れが失敗の大半を占める恐れがある。
そこで、**普通の返事は文章のまま**にし、構造が要るものだけを決まった頭の行で書かせる。

- ``MEMO: {...}``  メモへの書き込みの提案（JSON 1 行）。暫定版の「MEMO:」を引き継ぐ
- ``TOOL: {...}``  道具の呼び出し（JSON 1 行）
- ``READ: <URL>``  ページを読む（読む手）
- ``[m12]`` のように、文章の中に根拠のメモ番号（memo.md の行番号）を角括弧で書く

例::

    日曜日です [m12]。
    MEMO: {"kind": "fact", "content": "テニスのコートは屋外"}

確信度の自己申告はやめた（4B の自己申告は当てにならないため）。
根拠の番号がメモに実在するかは、ハーネスが検査する。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

MEMO_KINDS: tuple[str, ...] = ("person", "promise", "fact", "lesson")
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
_EVIDENCE_RE = re.compile(r"\[(m\d+)\]")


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


def parse_reply(raw: str, json_loader: Any = None) -> Reply:
    """生の出力を読む。

    ``json_loader`` は MEMO / TOOL の中身（文字列）を dict にする関数。
    省略時は ``json.loads``。修復つきで読みたいときは ``guard.repair`` を使う関数を渡す。
    """
    load = json_loader or json.loads
    text, directives = split_reply(raw)
    reply = Reply(text=text, raw_directives=directives)
    reply.evidence = _EVIDENCE_RE.findall(text)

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

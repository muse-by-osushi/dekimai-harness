"""デキマイの返事の形。

返事は毎回、決まった形の JSON で受け取る。形はハーネスが検査し、
崩れていれば直すか差し戻す（設計原則 1）。

例::

    {
      "kind": "reply",
      "answer": "日曜日です",
      "confidence": "high",
      "evidence": ["promise-0003"],
      "tool_call": null,
      "memo_proposals": []
    }
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

ReplyKind = Literal["reply", "tool_call", "ask_muse"]
"""返事、道具の呼び出し、兄への質問の 3 種類。"""

Confidence = Literal["high", "low", "unknown"]
"""確信度。``unknown`` は「分からない」。"""

REPLY_KINDS: tuple[str, ...] = ("reply", "tool_call", "ask_muse")
CONFIDENCES: tuple[str, ...] = ("high", "low", "unknown")
MEMO_KINDS: tuple[str, ...] = ("person", "promise", "fact", "lesson")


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
class Reply:
    """検査を通ったあとの返事。"""

    kind: ReplyKind
    answer: str
    confidence: Confidence
    evidence: list[str] = field(default_factory=list)
    """根拠にしたメモの番号（例: ``promise-0003``）。"""
    tool_call: ToolCall | None = None
    memo_proposals: list[MemoProposal] = field(default_factory=list)


# Ollama の format / OpenAI 互換 API の response_format に渡す JSON スキーマ。
# スキーマを渡しても崩れる前提で、受け取ったあとに必ず検査を通す。
REPLY_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": list(REPLY_KINDS)},
        "answer": {"type": "string"},
        "confidence": {"type": "string", "enum": list(CONFIDENCES)},
        "evidence": {"type": "array", "items": {"type": "string"}},
        "tool_call": {
            "type": ["object", "null"],
            "properties": {
                "name": {"type": "string"},
                "arguments": {"type": "object"},
            },
            "required": ["name", "arguments"],
        },
        "memo_proposals": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": list(MEMO_KINDS)},
                    "content": {"type": "string"},
                    "when": {"type": ["string", "null"]},
                    "who": {"type": ["string", "null"]},
                },
                "required": ["kind", "content"],
            },
        },
    },
    "required": ["kind", "answer", "confidence", "evidence", "tool_call", "memo_proposals"],
}

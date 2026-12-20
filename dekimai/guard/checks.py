"""検査: 形式・根拠・表記を調べ、直すか差し戻すかを決める。

- 形の検査: 必須の項目、種類の値、文字数。
- 中身の検査: 自信が high なのに根拠が空なら low に下げる。根拠の番号がメモに実在するか。
- 表記の検査: 固有名詞の辞書と 1 文字違いの語（「テニス」→「デニス」）、
  日本語に無い簡体字（「之约」の「约」など）。自動では直さず差し戻す。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from dekimai.schema import CONFIDENCES, MEMO_KINDS, REPLY_KINDS, MemoProposal, Reply, ToolCall


@dataclass
class Problem:
    """検査で見つかった問題。差し戻しの文に使う。"""

    check: str
    """どの検査か（記録で数えるための名前）。"""
    message: str
    """モデルに伝える短い説明（日本語）。"""


# ---------- 形の検査 ----------

def check_shape(obj: dict[str, Any], max_answer_chars: int = 400) -> list[Problem]:
    """返事の形を調べる。"""
    problems: list[Problem] = []
    for key in ("kind", "answer", "confidence", "evidence", "tool_call", "memo_proposals"):
        if key not in obj:
            problems.append(Problem("shape", f"{key} がありません"))
    if problems:
        return problems
    if obj["kind"] not in REPLY_KINDS:
        problems.append(Problem("shape", f"kind は {', '.join(REPLY_KINDS)} のどれかです"))
    if obj["confidence"] not in CONFIDENCES:
        problems.append(Problem("shape", f"confidence は {', '.join(CONFIDENCES)} のどれかです"))
    if not isinstance(obj["answer"], str):
        problems.append(Problem("shape", "answer は文字列です"))
    elif len(obj["answer"]) > max_answer_chars:
        problems.append(Problem("length", f"answer は {max_answer_chars} 文字以内にしてください"))
    if not isinstance(obj["evidence"], list) or not all(isinstance(e, str) for e in obj["evidence"]):
        problems.append(Problem("shape", "evidence は文字列の配列です"))
    if obj["kind"] == "tool_call" and not isinstance(obj["tool_call"], dict):
        problems.append(Problem("shape", "kind が tool_call のときは tool_call を書いてください"))
    if not isinstance(obj["memo_proposals"], list):
        problems.append(Problem("shape", "memo_proposals は配列です"))
    else:
        for p in obj["memo_proposals"]:
            if not isinstance(p, dict) or p.get("kind") not in MEMO_KINDS or not p.get("content"):
                problems.append(Problem("shape", "memo_proposals の各項目には kind と content が必要です"))
                break
    return problems


def to_reply(obj: dict[str, Any]) -> Reply:
    """形の検査を通った dict を Reply にする。"""
    tc = obj.get("tool_call")
    return Reply(
        kind=obj["kind"],
        answer=obj["answer"],
        confidence=obj["confidence"],
        evidence=list(obj["evidence"]),
        tool_call=ToolCall(name=tc["name"], arguments=dict(tc.get("arguments") or {})) if tc else None,
        memo_proposals=[
            MemoProposal(kind=p["kind"], content=p["content"], when=p.get("when"), who=p.get("who"))
            for p in obj["memo_proposals"]
        ],
    )


# ---------- 中身の検査 ----------

def check_evidence(reply: Reply, memory_ids: Iterable[str]) -> list[Problem]:
    """根拠を調べ、根拠の無い断定は確信度を下げる（reply を書き換える）。

    根拠の番号がメモに無ければ差し戻す。
    """
    problems: list[Problem] = []
    known = set(memory_ids)
    missing = [e for e in reply.evidence if e not in known]
    if missing:
        problems.append(Problem("evidence", f"根拠の番号 {', '.join(missing)} はメモにありません"))
    if reply.kind == "reply" and reply.confidence == "high" and not reply.evidence:
        reply.confidence = "low"
        if not reply.answer.startswith("たぶん"):
            reply.answer = "たぶん" + reply.answer
    return problems


def check_promises_have_when(reply: Reply) -> list[Problem]:
    """約束の提案に「いつ」が無ければ差し戻す（聞き返させる）。"""
    return [
        Problem("memo_when", f"約束「{p.content}」の日時がありません。分からなければ兄に「いつですか」と聞いてください")
        for p in reply.memo_proposals
        if p.kind == "promise" and not p.when
    ]


# ---------- 表記の検査 ----------

def _hamming_one(a: str, b: str) -> bool:
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1


def check_names(text: str, dictionary: Iterable[str]) -> list[Problem]:
    """辞書の固有名詞と 1 文字だけ違う語があれば差し戻す。

    同じ長さで 1 文字違いだけを見る（「テニス」と「デニス」）。
    TODO: 1 文字の抜けや足しも見るか、誤検知の多さを評価セットで確かめて決める。
    """
    problems: list[Problem] = []
    for word in dictionary:
        n = len(word)
        if n < 2:
            continue
        for i in range(len(text) - n + 1):
            chunk = text[i : i + n]
            if chunk != word and _hamming_one(chunk, word):
                problems.append(Problem("name_dictionary", f"「{chunk}」は「{word}」の書き間違いではありませんか"))
                break
    return problems


# 日本語ではまず使わない簡体字の一部。足りないものは見つけたら足す。
SIMPLIFIED_ONLY: frozenset[str] = frozenset(
    "约们这说时对发过还现么为从进关门问间题见车东头实长书买卖吗"
)


def check_hanzi(text: str) -> list[Problem]:
    """日本語に無い漢字（簡体字）が混ざっていれば差し戻す。"""
    found = sorted({ch for ch in text if ch in SIMPLIFIED_ONLY})
    if found:
        return [Problem("hanzi_check", f"日本語に無い漢字「{''.join(found)}」が混ざっています。日本語で書き直してください")]
    return []


def retry_message(problems: list[Problem]) -> str:
    """差し戻しでモデルに渡す短い文。"""
    lines = ["返事に直してほしいところがあります。同じ形の JSON で書き直してください。"]
    lines += [f"- {p.message}" for p in problems]
    return "\n".join(lines)


GIVE_UP_ANSWER = "うまく答えられなかったので兄に回します。"
"""差し戻しを繰り返しても駄目だったときの定型の返事。"""

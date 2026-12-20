"""正規化: 壊れかけの JSON を、パースできる形に直す。

普通の返事は文章のままなので、修復をかけるのは MEMO / TOOL の行の JSON だけ。

暫定版の「全角引用符を半角へ」を引き継ぎ、前後の余計な文やコードの囲み、
最後の余計なカンマも外す。``json-repair`` が入っていれば最後にそれも通す。

直した内容はすべて ``RepairResult.applied`` に残し、記録する。
どの修復がよく働いているかを後で数えて、モデルを替えたときに外す判断に使う。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

_FULLWIDTH_QUOTES = {
    "\u201c": '"',  # “
    "\u201d": '"',  # ”
    "\uff02": '"',  # ＂
    "\u2018": "'",  # ‘
    "\u2019": "'",  # ’
}


def fullwidth_quotes(text: str) -> str:
    """JSON の構造に使われた全角引用符を半角にする。

    TODO: 文字列の中身として使われた全角引用符まで直してしまう。
    中身の「」は対象外なので実害は小さいはずだが、評価セットで確かめる。
    """
    for src, dst in _FULLWIDTH_QUOTES.items():
        text = text.replace(src, dst)
    return text


_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)


def strip_prose(text: str) -> str:
    """コードの囲みや、JSON の前後の余計な文を外す。

    最初の ``{`` から、対応する最後の ``}`` までを取り出す。
    """
    m = _FENCE_RE.search(text)
    if m:
        text = m.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end < start:
        return text.strip()
    return text[start : end + 1]


_TRAILING_COMMA_RE = re.compile(r",(\s*[}\]])")


def trailing_comma(text: str) -> str:
    """閉じ括弧の直前の余計なカンマを外す。"""
    return _TRAILING_COMMA_RE.sub(r"\1", text)


def json_repair_library(text: str) -> str:
    """``json-repair`` が入っていれば通す。入っていなければそのまま返す。"""
    try:
        from json_repair import repair_json  # type: ignore[import-not-found]
    except ImportError:
        return text
    return repair_json(text, ensure_ascii=False)


REPAIRS: dict[str, Callable[[str], str]] = {
    "fullwidth_quotes": fullwidth_quotes,
    "strip_prose": strip_prose,
    "trailing_comma": trailing_comma,
    "json_repair": json_repair_library,
}
"""文字列を直す修復。名前はモデル設定の ``repairs`` に書く。

``name_dictionary`` と ``hanzi_check`` は直さず差し戻す検査なので ``checks`` にある。
"""


@dataclass
class RepairResult:
    text: str
    applied: list[str] = field(default_factory=list)
    """実際に中身を変えた修復の名前。"""
    parsed: dict[str, Any] | None = None
    error: str | None = None


def repair_json(text: str, steps: tuple[str, ...] | list[str]) -> RepairResult:
    """指定の順に修復をかけ、JSON として読めたら返す。

    修復の前にまずそのまま読んでみて、読めればそれを返す（直しすぎを避ける）。
    ``REPAIRS`` に無い名前（検査の名前など）は飛ばす。
    """
    result = RepairResult(text=text)
    parsed = _try_parse(text)
    if parsed is not None:
        result.parsed = parsed
        return result
    for name in steps:
        fn = REPAIRS.get(name)
        if fn is None:
            continue
        fixed = fn(result.text)
        if fixed != result.text:
            result.applied.append(name)
            result.text = fixed
        parsed = _try_parse(result.text)
        if parsed is not None:
            result.parsed = parsed
            return result
    result.error = "修復しても JSON として読めませんでした"
    return result


def _try_parse(text: str) -> dict[str, Any] | None:
    try:
        value = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


class RepairingLoader:
    """``schema.parse_reply`` に渡す、修復つきの JSON の読み手。

    読んだ行ごとに、かけた修復を ``applied`` に積む（記録と評価で数える）。
    """

    def __init__(self, steps: tuple[str, ...] | list[str]) -> None:
        self.steps = steps
        self.applied: list[str] = []

    def __call__(self, text: str) -> dict[str, Any]:
        result = repair_json(text, self.steps)
        self.applied.extend(result.applied)
        if result.parsed is None:
            raise ValueError(result.error)
        return result.parsed

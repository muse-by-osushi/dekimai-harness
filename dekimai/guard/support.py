"""答えの根拠になっているメモの行を、ハーネスの側で探す。

モデルが根拠の番号を書かなかった答えでも、どの行に基づくかを記録に残すため。モデルが自分で書いた番号とは
混ぜない（記録では ``evidence`` と ``evidence_found`` に分ける。評価の採点が見るのはモデルの番号だけ）。

付け間違えるより付けない方がよいので、次を全部満たす行が 1 行だけのときに限る。

1. 手紙と同じ話題の行である（手紙の言葉が、どれも行にある。「ソウタさんの誕生日」を映画の約束の行に結びつけない）。
2. 答えで初めて出てきた中身（手紙には無い日付や言葉）が、その行にある。
3. 答えの年月日と曜日が、どれもその行か手紙にある（1 つでも食い違えば、その行の答えではない）。
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from typing import Any

_DATE = re.compile(r"(?:(\d{4})\s*[-/年]\s*)?(\d{1,2})\s*(?:[-/]|月)\s*(\d{1,2})\s*日?")
_WEEKDAY = re.compile(r"[月火水木金土日](?:曜日?)")
_WORD = re.compile(r"[ァ-ヶー]{2,}|[一-龠々]{2,}|[A-Za-z][A-Za-z0-9.]+")
_LABEL = re.compile(r"^(?:人物|約束|事実|教わったこと)\s*[:：]\s*")
_GENERIC = frozenset({"約束", "予定", "事実", "人物", "時間", "日時", "曜日", "何曜日", "何日", "何時", "今日", "明日", "昨日", "自分", "返事", "手紙",
                      "メモ", "持主"})
"""どの行にも出やすく、話題が同じだとは言えない言葉。"""
_NOT_ANSWER = re.compile(r"分から|わから|書かれてい(?:ない|ませ)|書いてい(?:ない|ませ)|ありません|見当たら|覚えてい(?:ない|ませ)|いつですか")


def _split(text: str) -> tuple[set[str], set[str]]:
    """文を、日付と曜日（食い違ってはいけないもの）と、中身の言葉に分ける。"""
    s = unicodedata.normalize("NFKC", text)
    hard: set[str] = set()
    for year, month, day in _DATE.findall(s):
        if 1 <= int(month) <= 12 and 1 <= int(day) <= 31:
            hard |= {f"{int(month)}/{int(day)}"} | ({f"{year}年"} if year else set())
    s = _DATE.sub(" ", s)
    hard |= {w[0] + "曜" for w in _WEEKDAY.findall(s)}
    words = set(_WORD.findall(_WEEKDAY.sub(" ", s))) - _GENERIC
    return hard, words


def find_support(answer: str, letter: str, memo_lines: Iterable[Any]) -> str | None:
    """答えの根拠になっている行の番号（``m3`` の形）。決められなければ None。"""
    if _NOT_ANSWER.search(answer):
        return None
    a_hard, a_words = _split(answer)
    l_hard, l_words = _split(letter)
    hits: list[tuple[int, str]] = []
    for line in memo_lines:
        m_hard, m_words = _split(_LABEL.sub("", line.text))
        topic = l_words if l_words <= m_words else set()
        new = ((a_hard - l_hard) & m_hard) | ((a_words - l_words) & m_words)
        if topic and new and a_hard <= m_hard | l_hard:
            hits.append((len(topic) + len(new), line.id))
    hits.sort(reverse=True)
    if not hits or (len(hits) > 1 and hits[0][0] == hits[1][0]):
        return None
    return hits[0][1]

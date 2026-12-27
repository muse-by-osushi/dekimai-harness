"""答えの根拠になっているメモの行を、ハーネスの側で探す。

モデルには番号を見せず、書かせない。どの行に基づくかは、ここで探して記録に残す（``evidence_found``）。
モデルが勝手に書いた番号（``evidence``）とは混ぜない。

付け間違えるより付けない方がよいので、次を全部満たす行が 1 行だけのときに限る。

1. 手紙と同じ話題の行である（手紙の言葉が、どれも行にある。「ソウタさんの誕生日」を映画の約束の行に結びつけない）。
   話題になる言葉（漢字 2 字以上、カタカナ、英字）が無い手紙は、「1 月 16 日は何の予定？」なら日付、
   「青い傘はどこ？」なら漢字 1 字の言葉で見る。ひらがなだけの言葉（「みかん」）では探せない。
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
_ONE_IN_LINE = re.compile(r"(?<![一-龠々])[一-龠](?![一-龠々])")
_ONE = re.compile(r"(?<![一-龠々])[一-龠](?=[はがをにのともや、。,？?！!\s」]|$|です|でし|だ|から|まで|って[どなだい何誰、？?\s]|い(?![たてまっ]))")
"""漢字 1 字の言葉（「傘は」「駅に」「青い」）。「置いた」「買って」のような動きの言葉は、言い方が変わりやすいので数えない。"""
_ONE_GENERIC = frozenset("何日月年時分人今前後私兄姉弟妹誰方事物所中上下次朝昼夜家者的火水木金土曜")
"""どの行にも出やすいか、曜日や時刻の一部になりやすい字。"""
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


def _ones(text: str, pattern: re.Pattern[str]) -> set[str]:
    return set(pattern.findall(_DATE.sub(" ", unicodedata.normalize("NFKC", text)))) - _ONE_GENERIC


def find_support(answer: str, letter: str, memo_lines: Iterable[Any]) -> str | None:
    """答えの根拠になっている行の番号（``m3`` の形）。決められなければ None。"""
    if _NOT_ANSWER.search(answer):
        return None
    a_hard, a_words = _split(answer)
    l_hard, l_words = _split(letter)
    l_dates = {x for x in l_hard if "/" in x or x.endswith("年")}  # 曜日だけの手紙は、いつの話か決まらないので数えない
    l_ones = _ones(letter, _ONE)
    a_new = (a_words | _ones(answer, _ONE)) - l_words - l_ones
    hits: list[tuple[int, str]] = []
    for line in memo_lines:
        text = _LABEL.sub("", line.text)
        m_hard, m_words = _split(text)
        m_words |= _ones(text, _ONE_IN_LINE)
        # 話題になる言葉、日付、漢字 1 字の言葉の順に、手紙にあるもので見る
        topic, having = (l_words, m_words) if l_words else (l_dates, m_hard) if l_dates else (l_ones, m_words)
        new = ((a_hard - l_hard) & m_hard) | (a_new & m_words)
        if topic and topic <= having and new and a_hard <= m_hard | l_hard:
            hits.append((len(topic) + len(new), line.id))
    hits.sort(reverse=True)
    if not hits or (len(hits) > 1 and hits[0][0] == hits[1][0]):
        return None
    return hits[0][1]

"""メモの中身から落ちた曜日や時刻を、手紙と照らして補う。

「町内の花壇の水やりは金曜日やで。メモしておいて」に、qwen3.5:4b は「町内の花壇の水やり」だけをメモに書いた（2026-12-27、Mac）。
曜日は when の側に書くつもりだったようで、差し戻す前の 1 回目から中身に入っていない。差し戻しの文を変えても直らないので、
保存する前にハーネスが見る。

- メモの元になった文を手紙から探し、その文にある曜日・日付・時刻・「毎朝」などが、中身にも when にも無ければ補う。
- **はっきりしているときだけ補う。** 同じ種類の言葉が 2 つある（「金曜やなくて土曜」）、別の話の節にある、などのときと、
  人の名前が落ちたときは、中身は変えずに返事で知らせる。
- 「明日」「来週」は補わない。後から読むと、いつのことか分からなくなるため。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date

_SENTENCE_RE = re.compile(r"[^。！!？?\n]+[。！!？?]?")
_CLAUSE_RE = re.compile(r"[^、,]+[、,]?")
_TOKEN_RE = re.compile(r"[一-龯々]+|[ァ-ヴー]{2,}|[A-Za-z0-9]{2,}")
_SPAN = r"(?:から|まで)?"
_DAY = r"(?:[月火水木金土日]・)*[月火水木金土日]曜日?"
_WEEKDAY_RE = re.compile(rf"(?<![一-龯])(?:(?:毎週|隔週|第[1-5一二三四五](?:と第?[1-5一二三四五])?)の?)?{_DAY}(?!大工)(?:(?:と|や|・|、|から){_DAY})*{_SPAN}")
_DATE_RE = re.compile(r"(?:(?:\d{4}年)?(?P<m>\d{1,2})月(?P<d>\d{1,2})日|\d{4}-(?P<m2>\d{1,2})-(?P<d2>\d{1,2})"
                      rf"|(?<![\d/])(?P<m3>\d{{1,2}})/(?P<d3>\d{{1,2}})(?![\d/])){_SPAN}")
_TIME_RE = re.compile(r"(?P<ap>午前|午後|朝|夕方|夜)?の?(?:(?P<h>\d{1,2})時(?!間)(?:(?P<half>半)|(?P<mi>\d{1,2})分)?|(?P<h2>\d{1,2}):(?P<mi2>\d{2}))" + _SPAN)
_HABIT_RE = re.compile(r"毎(?:日|朝|晩|夕|週(?!の?[月火水木金土日]曜)|月|年)|平日|週末|月末|月初め?|(?:週|月|年|日)に?\d+回|\d+日おき")
_NAME_RE = re.compile(r"[一-龯々ァ-ヴーA-Za-z]{1,10}(?:さん|くん|君|ちゃん|様|先生)")
_NOT_NAMES = re.compile(r"^(?:デキマイ|Muse|muse|ミューズ|兄|弟|姉|妹|皆|みな|客|神|王|奥|お?[母父子孫]|何|誰|仏|様|先生)")
_ASK_RE = re.compile(r"[？?]$|(?:っけ|かな|ですか|ますか)[。！!]?$")
_NOT_RE = re.compile(r"(?:じゃ|では|や|と)な[くい]|ちゃう|違[いう]|以外|変[わえ]|ずら|移")
"""曜日や時刻が 1 つでも、そのまま補うと意味が変わる言い方。"""

_RELATIVE_RE = re.compile(r"明日|あした|あす|明後日|あさって|今日|きょう|昨日|きのう|(?:今|来|再来|先)[週月]|今度|次の|この前")
"""読む日で意味が変わる言葉。when に日付が無いのに「来週の土曜」から「土曜」だけを足すと、毎週の話に見える。"""


@dataclass(frozen=True)
class Found:
    kind: str
    word: str
    value: object


@dataclass(frozen=True)
class Filled:
    content: str
    added: tuple[str, ...] = ()
    """中身に足した言葉。"""
    missing: tuple[str, ...] = ()
    """落ちているが、足さなかった言葉。返事で知らせる。"""


def _plain(text: str) -> str:
    """見比べる形。全角の数字を半角にし、「朝 10 時」のような日本語のまわりの空白を外す。"""
    return re.sub(r"[ \t]+(?=[^\x00-\x7f])|(?<=[^\x00-\x7f])[ \t]+", "", unicodedata.normalize("NFKC", text))


def _find(text: str) -> list[Found]:
    """文にある、いつの言葉と人の名前。"""
    out: list[Found] = []
    for m in _WEEKDAY_RE.finditer(text):
        out.append(Found("曜日", m.group(0), "".join(re.findall("(?<!曜)[月火水木金土日](?=曜|・)", m.group(0)))))
    for m in _DATE_RE.finditer(text):
        month, day = (m["m"] or m["m2"] or m["m3"]), (m["d"] or m["d2"] or m["d3"])
        out.append(Found("日付", m.group(0), (int(month), int(day))))
    for m in _TIME_RE.finditer(text):
        hour, minute = int(m["h"] or m["h2"]), 30 if m["half"] else int(m["mi"] or m["mi2"] or 0)
        out.append(Found("時刻", m.group(0).lstrip("の"), (hour % 12, minute)))
    for m in _HABIT_RE.finditer(text):
        out.append(Found("習慣", m.group(0), m.group(0)))
    for m in _NAME_RE.finditer(text):
        if not _NOT_NAMES.match(m.group(0)):
            out.append(Found("名前", m.group(0), re.sub(r"(?:さん|くん|君|ちゃん|様|先生)$", "", m.group(0))))
    return out


def _pairs(text: str) -> set[str]:
    """中身を比べるための、言葉の中の隣り合う 2 字（1 字の漢字と英数字はそのまま）。"""
    out: set[str] = set()
    for token in _TOKEN_RE.findall(text):
        out |= {token.lower()} if token.isascii() else {token[i:i + 2] for i in range(len(token) - 1)} or {token}
    return out


def _source(content: str, body: str) -> str | None:
    """メモの元になった文。中身の言葉の半分より多くを含み、いちばん近いものが 1 つに決まるときだけ。"""
    words = _pairs(content)
    if not words:
        return None
    ranked = sorted(((len(words & _pairs(s)) / len(words), s.strip()) for s in _SENTENCE_RE.findall(body)),
                    key=lambda x: x[0], reverse=True)
    if not ranked or ranked[0][0] <= 0.5 or (len(ranked) > 1 and ranked[1][0] == ranked[0][0] and ranked[1][1] != ranked[0][1]):
        return None
    return ranked[0][1]


def _same_topic(content: str, sentence: str) -> str:
    """文の中で、メモの話をしている所。「水やりは、金曜日」「金曜日、15 時から」「毎朝、薬を」のように、話が続いている節はつなげる。"""
    parts: list[str] = []
    for clause in _CLAUSE_RE.findall(sentence):
        if parts and re.search(r"(?:[はの]|[一-龯])[、,]$|^(?:[^、,]{0,2}(?:毎[日朝晩夕週月年]|曜日?|時半?)に?)[、,]$", parts[-1]):
            parts[-1] += clause
        else:
            parts.append(clause)
    words = _pairs(content)
    return max(parts, key=lambda p: len(words & _pairs(p)))


def _in_when(found: Found, when: str | None) -> bool:
    """when（年-月-日、時刻つきのこともある）が、もうその言葉を表しているか。"""
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{1,2}):(\d{2}))?", when or "")
    if not m:
        return False
    if found.kind == "日付":
        return True
    if found.kind == "時刻":
        return m.group(4) is not None
    if found.kind == "曜日" and not found.word.startswith(("毎週", "隔週", "第")):
        try:
            return "月火水木金土日"[date(int(m[1]), int(m[2]), int(m[3])).weekday()] == found.value
        except ValueError:
            return False
    return False


def _has(found: Found, text: str) -> bool:
    if found.kind == "曜日":
        return all(re.search(rf"{d}曜|[（(・]{d}[）)・]|毎週{d}", text) for d in str(found.value))
    if found.kind in ("名前", "習慣"):
        return str(found.value) in text
    return any(f.kind == found.kind and f.value == found.value for f in _find(text))


def _conflicts(found: Found, mine: str) -> bool:
    """中身に、同じ種類の違う言葉（手紙は金曜日、メモは土曜日）があるか。足すと、どちらか分からないメモになる。"""
    for f in _find(mine):
        if f.kind == found.kind and f.kind != "名前" and f.value != found.value:
            return not (f.kind == "曜日" and set(str(f.value)) <= set(str(found.value)))
    return False


def fill_memo(content: str, when: object, who: object, body: str, others: str = "") -> Filled:
    """メモの中身と手紙を比べ、落ちた曜日や時刻を補う。``others`` は同じ返事のほかのメモの中身（そちらに入っていれば足さない）。"""
    mine = _plain(content)
    sentence = _source(mine, _plain(body))
    if sentence is None or _ASK_RE.search(sentence):
        return Filled(content)
    known = f"{mine}\n{who or ''}\n{_plain(others)}"
    lost = [f for f in _find(sentence) if not _has(f, known) and not _in_when(f, str(when) if when else None)]
    if not lost:
        return Filled(content)
    near = _same_topic(mine, sentence)
    unclear = bool(_NOT_RE.search(near)) or (not when and bool(_RELATIVE_RE.search(near)))
    here = _find(near)
    added, missing = [], []
    for f in dict.fromkeys(lost):
        same_kind = {x.value for x in here if x.kind == f.kind}
        sure = f.kind != "名前" and same_kind == {f.value} and not unclear and not _conflicts(f, mine)
        if sure:
            added.append(f.word)
        elif f in here:  # 別の話の節にある言葉は、落ちたのではない
            missing.append(f.word)
    added, missing = list(dict.fromkeys(added)), list(dict.fromkeys(missing))
    return Filled(f"{content}（{'、'.join(added)}）" if added else content, tuple(added), tuple(missing))

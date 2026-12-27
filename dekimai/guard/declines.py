"""「これはメモしなくていい」と断られたことを読む。

保存してよい手紙かは「メモ」「覚え」などの言葉があるかで見るので、「メモしなくていいからね」にも当てはまる。
モデルが ``MEMO:`` の行を書けば、断られたことまで保存されていた（2026-12-27）。そこで、断る言い方を先に読む。

- 断りだけの手紙では、何も保存しない。
- 「花見はメモして、お茶はメモしなくていい」のように両方あれば、メモの中身がどちらの話に近いかで決める。
  **決めきれないときは保存する。** 頼まれたメモが落ちるより、余分な 1 行の方が、返事の頭の「メモに書いた」で気づけて消せる。
- 「メモしないと忘れる」「メモしなくていいかな？」「メモしなくてはいけない」「忘れないで」は、断りとはみなさない。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_WORD = r"(?:メモ|記録|記憶)"
_P = r"(?:に|へ|は|を|も|とか|まで|の)*、?(?:別に|特に|わざわざ|もう|無理に|今回は|今日は)?"
_OK = r"(?:いい|良い|よい|よか|ええ|えぇ|大丈夫|だいじょうぶ|OK|ＯＫ|オッケー|かまわ|構わ|かまへん|結構|平気|問題)"
_END = r"(?=ね|な(?!い)|よ|や|ください|下さい|くれ|ほし|欲し|もら|いただ|ちょうだい|頂戴|お願|頼|から|けど|し|[\s、。！!〜ー…）)]|$)"
_STEM = (
    rf"(?:{_WORD}{_P}(?:して(?:おい)?(?:くれ|もらわ)|(?:残し|書い|入れ)て(?:おい)?(?:くれ|もらわ)|し(?:ておか|とか)?|せ|取ら|とら|"
    r"残(?:さ|しておか|しとか)|のこさ|書(?:か|いておか|いとか|き留め|きとめ)|入れ(?:ておか|とか)?|いれ|つけ|付け|足さ)"
    r"|メモら|覚え(?:て(?:おか|い|くれ|もらわ)?|とか)?|おぼえ(?:て(?:おか)?|とか)?)"
)
_NOT = (
    rf"(?:な(?:くて|くっても|くても|くったって|くたって)も?{_OK}"
    rf"|んで(?:も)?{_OK}|んく(?:て|ても){_OK}|ん(?:といて|とって|とこ)"
    rf"|ない(?:で|まま)(?:{_OK}|お(?:いて|こう)|ほし|欲し|{_END[3:]}"
    rf"|ないように(?:ね|して(?![るい])|お願|頼|[\s、。！!]|$)|ずに(?:いて|おいて|お願|聞))"
)
_NONE = (
    r"(?:いらな|いらん|いりませ|要らな|要らん|要りませ|不要|無用|結構です|(?:する)?必要(?:は|も)?(?:な|無|あ[りら])|(?:なし|無し|ナシ)(?:で" + _OK
    + r"|でお願|で頼|で[\s。！!]|で$|[\sねや、。！!]|$)|やめ(?:て|とい|とこ)|するほど(?:の(?:こと|話))?(?:で|じゃ)(?:は|も)?な|(?<=は)(?:もう)?(?:いい|ええ)(?:よ|で|わ|から))"
)
_STOP = r"(?:する|とる|取る|残す|書く|入れる)な(?![らんのどあぁい])"
_FORGET = r"忘れて(?:も)?(?:" + _OK + r"|ください|下さい|くれ|ね|や|[\s。！!]|$)"
_DECLINE_RE = re.compile(rf"{_STEM}{_NOT}|{_WORD}{_P}(?:{_NONE}|{_STOP})|覚え(?:る|とく)な(?![らんのどあぁい])|{_FORGET}")
_BARE_DECLINE_RE = re.compile(rf"(?:し|書か|残さ|入れ|せ)(?:なくて(?:も)?|んで(?:も)?){_OK}|いらな|いらん|いりませ|要らな|要らん|不要")
"""「花見はメモして、お茶はしなくていい」の後ろのように、同じ文の前でメモの話をしているときだけ断りと読む言い方。"""
_NOT_DECLINE_AFTER_RE = re.compile(
    r"^[^、。！!？?\n]{0,6}?(?:なら|くらい|ぐらい|ように|とき|時は|場合|方法|理由|わけ|もの[はもがをと]|こと[はもがをと]|とは|"
    r"(?:と|って)(?:言|いう|いわ|聞|書いて))|^[^、。！!？?\n]*?(?:かな|かなぁ|でしょうか|ですか|ますか|のか|っけ|やろか)")
"""断る言い方のすぐ後ろにあれば、断っていないとみなす続き（条件、伝え聞き、自分への問い）。"""

_ASK_RE = re.compile(
    r"(?:メモ|記録|記憶|覚え|書い|残し|入れ|控え)(?:(?!教え)[^。！!？?\n]){0,12}?(?:とい|とっ|てお[いこ]|と?て)(?:て)?"
    r"(?:ほし|欲し|や|な|ね|ちょうだい|くれ|くだ|もら[えい]|[\s、。！!]*$)|メモ(?:を)?(?:よろ|頼|たの|お願)|(?:メモ|記録)(?:ね|な|や)?[\s、。！!]*$|忘れないで")
"""断りのある手紙の中で、別に頼まれているメモの言い方（「花見は書いといて」のように、メモの字が無いものも拾う）。"""
_PAST_RE = re.compile(r"くれて|くれた|もらって|ありがと")

_QUOTE_RE = re.compile(r"「[^「」]*」|『[^『』]*』")
_CLAUSE_RE = re.compile(r"(?<=[。！!？?\n、])(?<!メモは、)(?<!記録は、)|(?<=けど)(?=[^、。])|(?<=から)(?=[^、。ねなやで])|(?<=ので)(?=[^、。])")
_THIS_RE = re.compile(r"これ|それ|あれ|この|その|あの|さっき|今の|いまの|上の")
_ELSE_RE = re.compile(r"ほか|他[のはに]|あとは|後は|残り|以外")
_FILLER_RE = re.compile(
    r"これ|それ|あれ|この|その|あの|さっき|今の|いまの|上の|話|事|件|分|方|全部|代わり|最後|別|特|後|他|残り?|以外|頼|お願い?|大丈夫|書|入|控|忘|覚|記録|記憶|メモ|必要|不要|無用|要|OK")
_TOKEN_RE = re.compile(r"[一-龥々〆]+|[ァ-ヶー]{2,}|[A-Za-z0-9]{2,}")


def _tokens(text: str) -> list[str]:
    """中身の語（漢字、カタカナ、英数字の続き）。無ければ、ひらがなの 3 文字組。"""
    found = _TOKEN_RE.findall(text)
    if found:
        return found
    flat = re.sub(r"[^ぁ-ん]", "", text)
    return [flat[i : i + 3] for i in range(len(flat) - 2)]


def _closeness(content: str, topic: str) -> float:
    """メモの中身の語のうち、その話に出てくるものの割合。"""
    tokens = _tokens(content)
    return sum(t in topic for t in tokens) / len(tokens) if tokens else 0.0


@dataclass(frozen=True)
class MemoDeclines:
    """手紙の中の、断られた話と、頼まれた話。"""

    declined: tuple[str, ...] = ()
    asked: tuple[str, ...] = ()
    everything_else: bool = False
    """「あとはメモしなくていい」のように、頼んだもの以外を全部断っているか。"""
    rest: str = ""
    """断る言い方を除いた手紙の本文。"""

    def __bool__(self) -> bool:
        return bool(self.declined)

    @property
    def all(self) -> bool:
        """断りだけで、別に頼まれたメモは無いか。"""
        return bool(self.declined) and not self.asked

    def refuses(self, content: str) -> bool:
        """このメモの中身は、断られた話か。決めきれなければ False（保存する）。"""
        if not self.declined:
            return False
        if not self.asked:
            return True
        no = max(_closeness(content, t) for t in self.declined)
        yes = max(_closeness(content, t) for t in self.asked)
        return no > yes or (self.everything_else and yes == 0)


def read_declines(body: str) -> MemoDeclines:
    """手紙の本文から、メモを断っている所を読む。「」の中は、人の言葉や例なので断りには数えない。"""
    masked = _QUOTE_RE.sub(lambda m: "〇" * len(m[0]), body)
    if not (_DECLINE_RE.search(masked) or _BARE_DECLINE_RE.search(masked)):
        return MemoDeclines(rest=body)

    cuts = [0, *(m.start() for m in _CLAUSE_RE.finditer(masked) if 0 < m.start() < len(masked)), len(masked)]
    clauses: list[tuple[str, str, str, int]] = []  # 種類、元の文、覆った文、何番目の文か
    blanked = list(body)
    sentence = 0
    memo_talk = False
    for start, end in zip(cuts, cuts[1:]):
        text = masked[start:end]
        question = bool(re.search(r"[？?]\s*$", text))
        spans = [m for m in _DECLINE_RE.finditer(text) if not question and not _NOT_DECLINE_AFTER_RE.search(text[m.end():])]
        if not spans and memo_talk and not question:
            spans = [m for m in _BARE_DECLINE_RE.finditer(text) if not _NOT_DECLINE_AFTER_RE.search(text[m.end():])]
        left = list(text)
        for m in spans:
            left[m.start():m.end()] = "　" * (m.end() - m.start())
            blanked[start + m.start():start + m.end()] = "　" * (m.end() - m.start())
        asks = not question and not _PAST_RE.search(text) and _ASK_RE.search("".join(left).strip())
        kind = "asked" if asks else "declined" if spans else ""
        memo_talk = memo_talk or bool(kind)
        clauses.append((kind, body[start:end], "".join(left), sentence))
        if re.search(r"[。！!？?\n]\s*$", text):
            sentence, memo_talk = sentence + 1, False

    if not any(kind == "declined" for kind, *_ in clauses):
        return MemoDeclines(rest=body)
    topics: dict[str, list[str]] = {"asked": [], "declined": []}
    everything_else = False
    used: set[int] = set()
    last_topic = ""
    for i, (kind, raw, left, number) in enumerate(clauses):
        if not kind:
            continue
        own = "〇" in left or bool(_tokens_of_topic(left))
        before: list[int] = []
        for j in range(i - 1, -1, -1):
            if clauses[j][0]:
                break
            before.insert(0, j)
        if own and not _THIS_RE.search(left):  # 自分の話を持っている節は、同じ文の前だけを足す
            before = [j for j in before if clauses[j][3] == number]
        near = before
        if not own and not before:  # 「これはメモしなくていいけど、兄はお茶を飲んだ」のように、話が後ろに来る
            near = []
            for j in range(i + 1, len(clauses)):
                if clauses[j][0] or clauses[j][3] != number:
                    break
                near.append(j)
        near = [j for j in near if j not in used]
        used.update(near)
        topic = " ".join([*(clauses[j][1] for j in near), raw]) if near or own else last_topic
        last_topic = topic or last_topic
        topics[kind].append(topic)
        everything_else = everything_else or (kind == "declined" and bool(_ELSE_RE.search(left)))
    return MemoDeclines(tuple(topics["declined"]), tuple(topics["asked"]), everything_else, "".join(blanked))


def _tokens_of_topic(left: str) -> list[str]:
    """節の中の、断る・頼む言い方と「これ」などを除いた、話の中身の語。"""
    return _TOKEN_RE.findall(_FILLER_RE.sub(" ", left))

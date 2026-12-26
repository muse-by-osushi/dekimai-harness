"""検査: 形式・根拠・表記を調べ、直すか差し戻すかを決める。

- 形の検査: 頭の行（MEMO / TOOL / READ）が読めるか、文章の長さ。
- 中身の検査: 根拠の番号がメモに実在するか、約束に日時があるか、書いていないメモを書いたと言っていないか、
  MEMO の行の例を写しただけでないか。
- 表記の検査: 固有名詞の辞書と 1 文字違いの語（「テニス」→「デニス」）、
  日本語に無い簡体字（「之约」の「约」など）。自動では直さず差し戻す。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import re

from dekimai.guard.memo_claim import claims_memo
from dekimai.schema import DATE_RE, EXAMPLE_CONTENTS, Reply, find_evidence


@dataclass
class Problem:
    """検査で見つかった問題。差し戻しの文に使う。"""

    check: str
    """どの検査か（記録で数えるための名前）。"""
    message: str
    """モデルに伝える短い説明（日本語）。"""


# ---------- 形の検査 ----------

def check_directives(reply: Reply) -> list[Problem]:
    """頭の行（MEMO / TOOL / READ）で読めなかったものを差し戻す。"""
    return [Problem(f"directive_{e.directive.lower()}", e.message) for e in reply.errors]


_LEFTOVER_DIRECTIVE_RE = re.compile(r"(MEMO|TOOL|READ)[`* \t]*[:：][`* \t]*(?:\{|https?://)")


def check_leftover_directives(reply: Reply) -> list[Problem]:
    """頭の行の書き方が文章に残っていれば差し戻す。そのまま送ると、何も起きないうえに書き方が相手に見える。"""
    m = _LEFTOVER_DIRECTIVE_RE.search(reply.text)
    if m is None:
        return []
    return [Problem("directive_inline", f"{m.group(1)}: が文章の中にあるので、読み取れません。文章とは別の行に、"
                                        f"{m.group(1)}: から始めて、記号で囲まずに 1 行で書いてください")]


def check_length(reply: Reply, max_chars: int = 400) -> list[Problem]:
    """文章の長さを調べる。"""
    if len(reply.text) > max_chars:
        return [Problem("length", f"返事は {max_chars} 文字以内にしてください")]
    return []


# ---------- 中身の検査 ----------

def check_evidence(reply: Reply, memory_ids: Iterable[str]) -> list[Problem]:
    """文章に書かれた根拠の番号がメモに実在するかを調べる。無い番号は差し戻す。

    確信度の自己申告はやめたので、根拠の無い断定を見分けるのは評価セットの「分からないと言える」で測る。
    """
    known = set(memory_ids)
    missing = [e for e in reply.evidence if e not in known]
    if missing:
        return [Problem("evidence", f"根拠の番号 {', '.join(missing)} はメモにありません")]
    return []


def check_promises_have_when(reply: Reply, ask: str = "兄") -> list[Problem]:
    """約束の提案に「いつ」が無いか、日付の形でなければ差し戻す（例の YYYY-MM-DD の写しもここで止まる）。"""
    problems = [
        Problem("memo_when", f"約束「{p.content}」の日時がありません。分からなければ{ask}に「いつですか」と聞いてください")
        for p in reply.memo_proposals
        if p.kind == "promise" and not p.when
    ]
    if any(p.when and not DATE_RE.search(str(p.when)) for p in reply.memo_proposals):
        problems.append(Problem("memo_when", "MEMO の when は、手紙にある日付を数字の年-月-日で書いてください。日付の決まらない"
                                             "ことなら kind を fact にして、when は書かないでください"))
    return problems


MEMO_HOW_TO = ('次の行に MEMO: {"kind": "fact", "content": "覚えること"} の形で書いてください'
               "（約束なら kind は promise で when に年月日）")
"""メモの行の書き方。「覚えること」のまま写されたら ``check_examples`` が差し戻す。"""


def check_memo_claim(reply: Reply, asked: bool, can_save: bool, backed: bool = False,
                     small_talk: bool = False) -> list[Problem]:
    """メモに残らないのに「メモしました」と言う返事を差し戻す。

    ``asked``: 手紙がメモを頼んでいるか。``can_save``: この回の ``MEMO:`` の行は保存されるか
    （頼まれていない手紙と、ページを読んだ回は保存しない）。
    ``backed``: この手紙でもう書いた（道具の往復の前の回で書いた、作業フォルダにメモのファイルを作った）か。

    頼まれていない手紙で、確かめた根拠の番号を付けて「前にメモしました [m3]」と言うのは、今あるメモの話なので止めない。
    番号が実在するかは ``check_evidence`` が見る。
    """
    if backed or (reply.memo_proposals and can_save) or not claims_memo(reply.text, asked):
        return []
    if not asked and reply.evidence:
        return []
    if any(e.directive == "MEMO" for e in reply.errors) or check_leftover_directives(reply):
        return []  # 行はあるが読めない。check_directives か check_leftover_directives が書き方を伝える
    if small_talk:
        return [Problem("memo_claim", "メモには何も書かれていません。「メモしました」とは書かずに、"
                                      "相づちや感想を 1〜2 文で自然に返してください")]
    if can_save and asked:
        return [Problem("memo_claim", "MEMO: の行が無いので、メモには何も書かれていません。" + MEMO_HOW_TO
                        + "。約束の日付が分からなければ、メモしたとは書かずに「いつですか」と聞いてください")]
    if can_save:
        return [Problem("memo_claim", "MEMO: の行が無いので、メモには何も書かれていません。前からメモにあることなら"
                        "「メモに書いてあります」と番号を付けて答えてください。これから書くなら、" + MEMO_HOW_TO)]
    return [Problem("memo_claim", "この返事ではメモに書けません。「メモしました」とは書かずに答えてください。"
                    "前からメモにあることなら「メモに書いてあります」と番号を付けてください")]


def check_examples(reply: Reply) -> list[Problem]:
    """MEMO の行の例を、穴埋めのまま写した返事を差し戻す（who の写しは ``MemoProposal`` が外す）。"""
    if any(p.content in EXAMPLE_CONTENTS for p in reply.memo_proposals):
        return [Problem("example", "MEMO の content が例のままです。手紙で頼まれた、覚える中身を書いてください")]
    return []


# ---------- 表記の検査 ----------

def _hamming_one(a: str, b: str) -> bool:
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1


def _script(ch: str) -> str:
    """語の切れ目を見るための文字の種類（カタカナ、英数字、それ以外）。"""
    if "\u30a0" <= ch <= "\u30ff" or ch == "ー":
        return "katakana"
    if ch.isascii() and (ch.isalnum() or ch == "_"):
        return "ascii"  # 道具の名前（ask_muse）も 1 語とみなす
    return ""


def _inside_longer_word(text: str, start: int, end: int) -> bool:
    """text[start:end] の前か後ろに、同じ種類の文字が続いているか（長い語の一部か）。"""
    before = _script(text[start - 1]) if start > 0 else ""
    after = _script(text[end]) if end < len(text) else ""
    first, last = _script(text[start]), _script(text[end - 1])
    return bool((before and before == first) or (after and after == last))


def check_names(text: str, dictionary: Iterable[str]) -> list[Problem]:
    """辞書の固有名詞と 1 文字だけ違う語があれば差し戻す。

    同じ長さで 1 文字違いだけを見る（「テニス」と「デニス」）。
    長い語の一部は見ない（「テキスト」の「テキス」は「テニス」の誤記ではない）。
    TODO: 1 文字の抜けや足しも見るか、誤検知の多さを評価セットで確かめて決める。
    """
    problems: list[Problem] = []
    for word in dictionary:
        n = len(word)
        if n < 2:
            continue
        for i in range(len(text) - n + 1):
            chunk = text[i : i + n]
            if chunk != word and _hamming_one(chunk, word) and not _inside_longer_word(text, i, i + n):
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


def check_tool_syntax(text: str, tool_names: Iterable[str]) -> list[Problem]:
    """道具の呼び出しが ``calc(...)`` のような関数風の書き方で文章に残っていれば差し戻す。

    読める書き方はハーネスが TOOL の行に直す（``guard.repair.call_directives``）ので、ここに残るのは
    直せなかったもの。そのまま返事に出すと、道具が動かないうえに書き方が兄に漏れる。
    """
    names = sorted(set(tool_names), key=len, reverse=True)
    if not names:
        return []
    pattern = re.compile(r"(?<![A-Za-z0-9_])(" + "|".join(re.escape(n) for n in names) + r")[（(]")
    m = pattern.search(text)
    if m:
        return [Problem("tool_syntax", f"{m.group(1)}(...) の書き方では道具は動きません。文章には書かず、"
                                       f'TOOL: {{"name": "{m.group(1)}", "arguments": {{...}}}} の 1 行で呼んでください')]
    return []


SMALL_TALK_DODGES: tuple[str, ...] = ("メモに", "メモには", "記録されて", "記録にありません", "兄に聞")
"""雑談への返事に出てきたら、メモや兄に逃げたとみなす言い方。"""


def check_small_talk(reply: Reply) -> list[Problem]:
    """雑談の手紙への返事で、メモを調べたり兄に聞こうとしたりしていれば差し戻す。"""
    if reply.tool_calls or reply.read_urls or any(w in reply.text for w in SMALL_TALK_DODGES):
        return [Problem("small_talk", "これは雑談です。メモを調べたり兄に聞いたりせず、道具も使わずに、"
                                      "相づちや感想を 1〜2 文で自然に返してください")]
    return []


_TO_MUSE_RE = re.compile(
    r"兄(?:の ?Muse ?)?に(?:は|も)?[^。！!？?\n「」]{0,8}?(?:確認(?:さ?せて|します|しておき|を)|聞きます|聞いておき|尋ねます|回します|伝えます|伝えておき"
    r"|相談します|(?:確認して|聞いて|尋ねて|相談して)み(?:ます|る))")
"""これから兄に聞く、伝える、と言っている。「兄に聞いてみてください」のような勧めは当てはまらない。"""


def check_muse_out_of_reach(reply: Reply) -> list[Problem]:
    """兄に手紙が届かない場所で「兄に確認します」と言う返事を差し戻す（言うだけで、何も起きないため）。"""
    if not _TO_MUSE_RE.search(reply.text):
        return []
    return [Problem("muse_out_of_reach", "ここから兄には聞けません。兄に確認するとは書かず、分からないことは、"
                                         "いま話している持ち主に直接聞いてください")]


_TALK_SENTENCE_RE = re.compile(r"(?:「[^」\n]*」|[^。！!？?\n])*[。！!？?]*[ \t]*\n*")
_RETRY_TALK_RE = re.compile(r"ご指摘(?:を|の|いただ|、|あり)|差し戻し|(?:MEMO|TOOL|READ)[^。\n]{0,8}行")
_RETRY_TALK_NEXT_RE = re.compile(r"べきでした|書き直し(?:ます|ました)|修正し(?:ます|ました)|訂正し(?:ます|ました)")
"""上の文に続くときだけ、差し戻しの話の続きとみなす言い方。"""


def strip_retry_talk(text: str, letter: str) -> str:
    """差し戻しのあとの返事から、差し戻しそのものへの受け答えを外す。

    「ご指摘ありがとうございます。MEMO: の行を忘れていました」は、ハーネスとモデルの間の話で、手紙の相手には
    何のことか分からない。手紙の側がその言葉を使っているときと、外すと何も残らないときは変えない。
    """
    kept: list[str] = []
    dropped = False
    for s in _TALK_SENTENCE_RE.findall(text):
        m = _RETRY_TALK_RE.search(s) or (_RETRY_TALK_NEXT_RE.search(s) if dropped else None)
        if m and m.group(0)[:3] not in letter and not find_evidence(s):
            dropped = True
            continue
        kept.append(s)
    out = "".join(kept).strip()
    return out if dropped and out else text


def retry_message(problems: list[Problem], closing: str = "") -> str:
    """差し戻しでモデルに渡す短い文。"""
    lines = ["返事に直してほしいところがあります。書き直してください。"]
    lines += [f"- {p.message}" for p in problems]
    return "\n".join(lines + ([closing] if closing else []))


RETRY_CLOSING = "直したことの説明やお礼は書かず、手紙への返事だけを書いてください。"
"""手紙の差し戻しの最後に足す文。"""


GIVE_UP_ANSWER = "うまく答えられなかったので兄に回します。"
"""差し戻しを繰り返しても駄目だったときの定型の返事。"""

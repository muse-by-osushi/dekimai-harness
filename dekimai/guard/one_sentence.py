"""「一文で」と頼む手紙を見分けて、その手紙のときだけ条件を添える。

「一文で教えて」に、qwen3.5:4b は 8 通中 6 通で二文以上を返した（2026-12-28、Mac の 36 通の比べ）。手紙の下に条件を書き添えると
8 通中 7 通が一文になったが、今度は「8GB」「4B モデル」のような自分の説明を、聞いていないのに混ぜた。常駐メモのモデルの行も
短くすると、8 通とも一文で、自分の説明は混ざらなかった。

- 添える文と短い行は、その比べで測ったものと同じにする。変えるなら測り直す。
- **「一文で」と頼んでいない手紙では、渡す文を 1 字も変えない。** 迷ったら頼んでいないとみなす（外れても、今までと同じ返事になるだけ）。
- モデルやメモリなど、自分のことを聞く手紙には、元の行を渡す。短い行では「お答えできません」と断った。
- 二文になっても差し戻さず、二文目も切らない。頼みが落ちたり、答えが消えたりする方が困る。守れたかは記録の ``one_sentence`` で数える。
- memo.md は書き換えない。変えるのは、その手紙で渡す文だけ。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import replace

from dekimai.memory import MemoLine, Tier

CONDITION = "この手紙の条件: 一文で"
"""今の手紙の下に添える文。デキマイだけが見る。"""
SHORT_SELF = "わたしは小さな AI。この Mac の中で動いている。"
"""自分のことを聞かない手紙で、モデルの行の代わりに渡す文。"""
_SELF_LINE_RE = re.compile(r"わたしは小さな AI。今のモデルは[^。]+で、[^。]+の中で動いている。")
"""常駐メモのモデルの行（``soul.md``）。モデルの名前が替わっても同じ形なら合う。違う書き方なら替えない。"""

_QUOTE_RE = re.compile(r"「[^「」]*」|『[^『』]*』")
_PLURAL = r"(?:く|う|える|る)?(?:の(?!ね|よ)|こと|練習|とき|癖|くせ)"
_NOT_ASKED = (
    r"(?!な|は(?:な|足|無|あか|だめ|ダメ|、?(?:書|言|答え)(?:けな|えな|られな))|も(?:な|ええ|いい|よ|良)|終わ|すま|済ま|足り|き[たるれ]"
    rf"|[^、。！!？?\n]{{0,8}}(?:くれた|くれて(?!へん|ない)|もらった|もらって|ありがと|できた|返っ|届い|だった|やった|書いた|書いてある|書いてあった)"
    rf"|(?:書|答え|言|返){_PLURAL})"
)
_ONE_RE = re.compile(
    r"(?<![〇零一二三四五六七八九十百\d０-９.．])(?:一|1|１)\s*文(?!字|章|節|面|化|科|通|例|献|明|庫|系|脈|法|目)(?:だけ|くらい|ぐらい|程度)?"
    rf"(?:で{_NOT_ASKED}|に(?:まとめ|し(?:て|ぼ)|絞|おさめ|収め|縮め)(?![^、。！!？?\n]{{0,6}}(?:くれた|くれて(?!へん|ない)|ありがと))|(?=\s*(?:[。！!？?\n]|$)))")
_NOT_WHOLE_RE = re.compile(
    r"(?:ず|づ)つ|それぞれ|箇条書き|一覧|表に|手順|全部で|(?:二|三|四|五|六|[2-9２-９])\s*(?:つ|個|文|行|通り|種類)|一つ目|1つ目"
    r"|(?:コード|関数|プログラム|スクリプト)[^。！!？?\n]{0,15}(?:書い|書く|書け|作っ|作る|作れ|出し|見せ|ちょうだい|ほし|欲し|と)"
    r"|ファイル|フォルダ|https?://|[\w-]\.(?:md|txt|py|csv|json|html|js|toml|yaml|log)\b", re.I)
"""ほかにも作るものがあり、「一文で」がどこまでの条件か決めきれない手紙。添えると、コードや一覧が落ちるかもしれない。"""
_ABOUT_SELF_RE = re.compile(
    r"モデル|メモリ|(?:何|なん)\s*(?:GB|ＧＢ|ギガ)|スペック|性能|Qwen|MacBook|パラメータ|AI|ＡＩ|人工知能|LLM|バージョン"
    r"|自己紹介|何者|なにもの|正体|自分(?:のこと|について|は)|どんな\s*(?:子|人|存在)|仕組み|しくみ|ハーネス|中身"
    r"|(?:どの|どんな|なんの|何の|何という|なんていう)[^。！!？?\n]{0,8}(?:Mac|パソコン|機械|コンピュータ)"
    r"|頭(?:は|って|の(?:中|大きさ|良さ|よさ))|(?:何|なに|なん|どこ|どの|どう)[^。！!？?\n]{0,12}動[いか]|動[いか][^。！!？?\n]{0,12}(?:何|なに|なん|どこ|どの)", re.I)


def asks_one_sentence(body: str) -> bool:
    """返事を一文にと頼んでいるか。「」の中、「一文ではなく」、「一文で書いてくれてありがとう」などは頼みに数えない。"""
    text = _QUOTE_RE.sub("〇", body)
    return bool(_ONE_RE.search(text)) and not _NOT_WHOLE_RE.search(text)


def asks_about_self(body: str) -> bool:
    """デキマイ自身のモデルや機械のことを聞いているか。迷ったら True（元の行を渡す。聞かれたことに答えられない方が困る）。"""
    return bool(_ABOUT_SELF_RE.search(_QUOTE_RE.sub("〇", body)))


def shorten_self(lines: Sequence[MemoLine]) -> list[MemoLine]:
    """常駐メモのモデルの行を、短い行に替えて返す。行が見つからなければそのまま。番号は変えない。"""
    out = []
    for x in lines:
        short = _SELF_LINE_RE.sub(SHORT_SELF, x.text, count=1) if x.tier is Tier.RESIDENT else x.text
        out.append(x if short == x.text else replace(x, text=short, raw=x.raw.replace(x.text, short)))
    return out


_ECHO_RE = re.compile(r"[ \t]*この手紙の条件[ \t]*[:：][ \t]*一文で[ \t]*[。.]?")


def drop_echo(raw: str) -> str:
    """デキマイが、添えた条件をそのまま写していたら外す。返事、メモ、次の履歴に残さないため。"""
    lines = []
    for ln in raw.splitlines():
        cut = _ECHO_RE.sub("", ln)
        if cut.strip() or cut == ln:
            lines.append(cut)
    return "\n".join(lines) if _ECHO_RE.search(raw) else raw


def count_sentences(text: str) -> int:
    """日本語の文の数。コードの囲み、「」と、かっこの中の句点は数えない。"""
    flat = re.sub(r"```.*?(?:```|\Z)", "\n", text, flags=re.S)
    flat = re.sub(r"「[^」]*」|『[^』]*』|（[^）]*）", "〇", flat)
    return len([x for x in re.split(r"[。！!？?\n]+", flat) if re.search(r"[ぁ-んァ-ヴ一-龥]", x)])

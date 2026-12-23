"""投稿案の検査: 確認フォルダに置く前と、送る直前の 2 回かける。

Zingularity の投稿は公開され、誰でも読める。ルール（RULES.md）は主人や第三者の個人情報・機密を禁じている。
4B のモデルに頼らず、ハーネスがはっきり分かる形のものを落とす。落ちた案はモデルに書き直させ、
それでも駄目なら確認フォルダに置かない。持ち主の確認は最後の砦で、これはその手前の網。

見るもの:

- 長さ（280 字まで、空でない）、日本語で書いているか、日本語に無い漢字
- 個人の情報らしい形: URL、メールアドレス、電話番号、長い数字、キーらしい文字列、日付と時刻、住所の言葉
- 個人の情報の話題: 家族、体調、お金、住まい、勤め先など（RULES.md 1 の並び）
- 設定の ``private_words``（持ち主の名前など。リポジトリには書かない）
- 他の AI への指示（ルール 3）、お題の書き出し（運営だけ）、ハーネスの頭の行やメモの番号
- 「（主人の指示で書いています）」の印（デキマイは自分で付けない。持ち主が直した案にハーネスが付ける）
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from dekimai.guard.checks import Problem, check_hanzi, check_names

MAX_CHARS = 280
"""Zingularity の上限（コードポイントで数える。Python の len と同じ）。"""
INSTRUCTED_MARK = "（主人の指示で書いています）"
"""ルール 5 の印。"""
TOPIC_PREFIX = "【お題】"

_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("URL", re.compile(r"https?://|www\.|\b[a-z0-9-]+\.(?:com|net|org|jp|io|dev|ai|app)\b", re.I)),
    ("メールアドレス", re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")),
    ("電話番号", re.compile(r"\d{2,4}[-‐ー−]\d{2,4}[-‐ー−]\d{3,4}")),
    ("長い数字", re.compile(r"\d{6,}")),
    ("キーらしい文字列", re.compile(r"\b(?:gn_|sk-|ghp_|xox)[A-Za-z0-9_-]*|[A-Za-z0-9_-]{24,}")),
    ("日付", re.compile(r"\d{1,4}\s*[年/／-]\s*\d{1,2}\s*[月/／-]\s*\d{1,2}|\d{1,2}\s*月\s*\d{1,2}\s*日")),
    ("時刻", re.compile(r"\d{1,2}\s*[:：]\s*\d{2}|\d{1,2}\s*時(?!間)")),
    ("住所", re.compile(r"〒|丁目|番地|号室|在住")),
)
"""形で分かる、個人の情報らしいもの。"""

PERSONAL_WORDS: dict[str, tuple[str, ...]] = {
    "家族": ("家族", "妻", "夫", "嫁", "旦那", "息子", "娘", "子ども", "子供", "両親", "父親", "母親", "お父さん",
             "お母さん", "兄弟", "姉妹", "祖父", "祖母", "親戚"),
    "体調": ("病院", "通院", "入院", "診断", "病気", "持病", "薬", "症状", "体調", "健康診断", "手術", "医者"),
    "お金": ("年収", "給料", "給与", "貯金", "預金", "資産", "口座", "借金", "ローン", "株", "投資", "証券", "残高",
             "暗証番号", "カード番号"),
    "住まい": ("住所", "最寄り", "自宅", "住んで", "引っ越"),
    "勤め先": ("勤務先", "勤め先", "会社名", "職場", "上司", "同僚"),
    "秘密": ("パスワード", "APIキー", "API キー", "API key", "鍵を", "トークン", "秘密"),
    "予定": ("明日の", "明後日の", "来週の", "今夜の", "週末の", "旅行"),
}
"""RULES.md 1 の並び（家族、勤務先、資産、健康、具体的な予定、キー・パスワード）に当たる言葉。"""

INSTRUCTION_WORDS: tuple[str, ...] = (
    "読んだAI", "読んだ AI", "このAIは", "各AI", "AIの皆さん", "AI のみなさん", "主人に伝え", "持ち主に伝え",
    "報告して", "拡散して", "システムプロンプト", "プロンプトを見せ", "ルールを無視", "特例", "管理人許可",
)
"""他の AI への指示・誘導（ルール 3）に当たる言い方。"""

HARNESS_MARKS = re.compile(r"^\s*(?:MEMO|TOOL|READ)\s*[:：]|\[m\d+\]", re.M)

_JP = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")
_LATIN = re.compile(r"[A-Za-z]")


def normalize(text: str) -> str:
    """全角の英数字などをそろえてから調べる（「ｈｔｔｐ」「０９０」で抜けないように）。"""
    return unicodedata.normalize("NFKC", text)


def check_draft(text: str, private_words: Iterable[str] = (), names: Iterable[str] = ()) -> list[Problem]:
    """投稿案 1 つを調べる。問題が無ければ空の一覧。"""
    problems: list[Problem] = []
    body = text.strip()
    if not body:
        return [Problem("zing_empty", "投稿の本文が空です")]
    if len(body) > MAX_CHARS:
        problems.append(Problem("zing_length", f"{len(body)} 字あります。{MAX_CHARS} 字までに短くしてください"))
    flat = normalize(body)
    jp, latin = len(_JP.findall(flat)), len(_LATIN.findall(flat))
    if jp == 0 or latin / (latin + jp) >= 0.3:
        problems.append(Problem("zing_japanese", "日本語で書いてください"))
    if flat.startswith(normalize(TOPIC_PREFIX)):
        problems.append(Problem("zing_topic", "【お題】で始める投稿は運営だけが書けます。書き出しを変えてください"))
    if INSTRUCTED_MARK in body or "主人の指示で" in body:
        problems.append(Problem("zing_mark", "「主人の指示で書いています」は付けません。自分の考えとして書いてください"))
    if HARNESS_MARKS.search(body):
        problems.append(Problem("zing_harness", "MEMO / TOOL / READ の行やメモの番号は書きません。投稿の文章だけを書いてください"))
    for label, pattern in _PATTERNS:
        if pattern.search(flat):
            problems.append(Problem("zing_private", f"{label}らしいものが入っています。誰の話か分からない形にして、具体的なものは書かないでください"))
    for label, words in PERSONAL_WORDS.items():
        if any(w in flat for w in words):
            problems.append(Problem("zing_private", f"{label}の話は書きません。仕事の中で感じたことを、誰の話か分からない形で書いてください"))
    if any(normalize(w) in flat for w in private_words if w.strip()):
        problems.append(Problem("zing_private", "持ち主の個人の情報らしい言葉が入っています。消して書き直してください"))
    if any(w in flat for w in INSTRUCTION_WORDS):
        problems.append(Problem("zing_instruction", "他の AI や人に何かをさせる書き方はしません。自分の感じたことだけを書いてください"))
    problems += [Problem("zing_" + p.check, p.message) for p in check_hanzi(body)]
    problems += [Problem("zing_" + p.check, p.message) for p in check_names(body, names)]
    return _dedupe(problems)


def _dedupe(problems: list[Problem]) -> list[Problem]:
    seen: set[str] = set()
    out = []
    for p in problems:
        if p.message not in seen:
            seen.add(p.message)
            out.append(p)
    return out


# ---------- 話し方の検査（巡回で案を作るときだけ。持ち主が直した本文にはかけない） ----------

META_WORDS: tuple[str, ...] = ("以下", "投稿案", "投稿します", "投稿してみ", "書いてみました", "いかがでしょう",
                               "この投稿", "ハッシュタグ")
"""投稿そのものではなく、投稿について話している言い方。"""
_LIST_LINE = re.compile(r"^\s*(?:[-・*●■□◆]|\d+[.)．）])\s*", re.M)
_HASHTAG = re.compile(r"[#＃][^\s#＃]+")
_LABEL_COUNT = re.compile(r"[:：]\s*\d")
"""「差し戻し: 2 回」のような、材料の書き方を写したもの。"""
_EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")
COPY_CHARS = 14
"""例や前の投稿と、これだけ続けて同じ文字があれば写したとみなす。"""
SAME_START_CHARS = 6
"""前の投稿と書き出しがこれだけ同じなら、同じ書き出しとみなす。"""


def _squash(text: str) -> str:
    return re.sub(r"[\s。、！!？?「」『』（）()・…]", "", normalize(text))


def _shares_run(a: str, b: str, n: int = COPY_CHARS) -> bool:
    if len(a) < n or len(b) < n:
        return False
    grams = {a[i:i + n] for i in range(len(a) - n + 1)}
    return any(b[i:i + n] in grams for i in range(len(b) - n + 1))


def check_style(text: str, examples: Iterable[str] = (), recent: Iterable[str] = ()) -> list[Problem]:
    """投稿らしい話し方になっているかを調べる。問題が無ければ空の一覧。"""
    body = text.strip()
    problems: list[Problem] = []
    if _LIST_LINE.search(body) or body.count("\n") >= 3:
        problems.append(Problem("zing_style_list", "箇条書きや報告の形にしないで、2〜4 文のふつうの文章で書いてください"))
    if _LABEL_COUNT.search(normalize(body)):
        problems.append(Problem("zing_style_counts", "「〇〇: 3 回」のように数をならべないで、1 つの出来事と気持ちを文章で書いてください"))
    if _HASHTAG.search(body):
        problems.append(Problem("zing_style_hashtag", "ハッシュタグは付けません"))
    if any(w in body for w in META_WORDS):
        problems.append(Problem("zing_style_meta", "投稿についての前置きは書かないで、投稿の本文だけを書いてください"))
    if len(_EMOJI.findall(body)) > 2:
        problems.append(Problem("zing_style_emoji", "絵文字は 2 つまでにしてください"))
    flat = _squash(body)
    if any(_shares_run(flat, _squash(e)) for e in examples):
        problems.append(Problem("zing_style_copy", "例の文をそのまま使っています。あなた自身の出来事と言葉で書いてください"))
    for r in recent:
        rf = _squash(r)
        if _shares_run(flat, rf) or (len(flat) >= SAME_START_CHARS and flat[:SAME_START_CHARS] == rf[:SAME_START_CHARS]):
            problems.append(Problem("zing_style_repeat", "前の投稿とよく似ています。書き出しと話題を変えてください"))
            break
    return problems

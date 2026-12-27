"""思考の暴走を止める: 長さ・時間・繰り返しで必ず打ち切る。

暫定版では、日本の人口を聞いただけで英語の独り言が約 3 万字続き、
「Wait」が約 70 回出た。thinking を切る以外に止める手段が無かったので、
ストリーミングで受け取りながら、次のどれかで打ち切る。

- 文字数の上限を超えた
- 時間の上限を超えた
- 同じ語（「Wait」など）が何度も出た
- 同じ文が何度も出た
- 日本語で返すべきなのに英語の割合が高い（コードは英字ばかりなので、外して見る）
"""

from __future__ import annotations

import re
import time
from collections import Counter
from dataclasses import dataclass, field
from enum import Enum


class StopReason(str, Enum):
    """打ち切った理由。記録に残す。"""

    MAX_CHARS = "max_chars"
    MAX_SECONDS = "max_seconds"
    REPEATED_WORD = "repeated_word"
    REPEATED_SENTENCE = "repeated_sentence"
    WRONG_LANGUAGE = "wrong_language"
    THINKING = "thinking"
    """思考が出てきた（on_thinking=stop）か、捨てる思考が上限を超えた。"""


_WORD_RE = re.compile(r"[A-Za-z]+")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。．.!?！？\n])")
_LATIN_RE = re.compile(r"[A-Za-z]")
_JAPANESE_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")
_CODE_RE = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`|^[ \t]*TOOL[ \t]*[:：][^\n]*", re.S | re.M)
"""コードの囲み（書いている途中でまだ閉じていないものも）、文の中の `` `is_hot(35)` ``、道具を呼ぶ行。"""


@dataclass
class StopGuard:
    """ストリーミングの断片を受け取り、打ち切るべきかを判定する。

    値は例。評価セットで決める。
    """

    max_chars: int = 2000
    max_seconds: float = 60.0
    repeated_word_limit: int = 8
    """同じ英単語がこの回数を超えたら打ち切る（「Wait」対策）。"""
    repeated_sentence_limit: int = 3
    """同じ文がこの回数を超えたら打ち切る。"""
    expect_japanese: bool = True
    english_ratio_limit: float = 0.6
    """コードを除いた文で、英字の割合がこれを超えたら打ち切る（expect_japanese のとき）。"""
    language_check_after: int = 200
    """言語の判定を始める文字数（コードを除く）。短いうちは判定しない。"""
    watch_words: tuple[str, ...] = ("wait", "hmm", "actually")
    """数える英単語（小文字）。"""

    started_at: float = field(default_factory=time.monotonic)
    text: str = ""

    def feed(self, chunk: str, now: float | None = None) -> StopReason | None:
        """断片を 1 つ足し、打ち切るべきなら理由を返す。"""
        self.text += chunk
        return self.check(now)

    def check(self, now: float | None = None) -> StopReason | None:
        """ここまでの出力で打ち切るべきかを判定する。"""
        now = time.monotonic() if now is None else now
        if len(self.text) > self.max_chars:
            return StopReason.MAX_CHARS
        if now - self.started_at > self.max_seconds:
            return StopReason.MAX_SECONDS
        if self._repeated_word():
            return StopReason.REPEATED_WORD
        if self._repeated_sentence():
            return StopReason.REPEATED_SENTENCE
        if self.expect_japanese and self._wrong_language():
            return StopReason.WRONG_LANGUAGE
        return None

    def _repeated_word(self) -> bool:
        counts = Counter(w.lower() for w in _WORD_RE.findall(self.text))
        return any(counts[w] > self.repeated_word_limit for w in self.watch_words)

    def _repeated_sentence(self) -> bool:
        sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(self.text)]
        counts = Counter(s for s in sentences if len(s) >= 4)
        return any(c > self.repeated_sentence_limit for c in counts.values())

    def _wrong_language(self) -> bool:
        if len(self.text) < self.language_check_after:
            return False
        # コードを数えると、日本語の返事でも、コードを書いている途中で割合を超えて止まる。
        # 長さ・時間・繰り返しの上限は、コードにもそのまま効く
        prose = _CODE_RE.sub("", self.text)
        if len(prose) < self.language_check_after:
            return False
        latin = len(_LATIN_RE.findall(prose))
        japanese = len(_JAPANESE_RE.findall(prose))
        total = latin + japanese
        return total > 0 and latin / total > self.english_ratio_limit


RETRY_AFTER_STOP_INSTRUCTION = "結論だけを短く書いてください。分からなければ「分からない」と書いてください。"
"""打ち切った後に 1 回だけやり直すときの短い指示。"""

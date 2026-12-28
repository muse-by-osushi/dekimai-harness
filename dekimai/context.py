"""文脈組み立て: 決まりごと、選んだメモ、手紙、タスクの経過を短く束ねる。

メモ全文を毎回入れる暫定版のやり方をやめ、``memory.select_memo_lines`` の 3 段
（常駐・普通・一時）で選んだ行だけを渡す。行の番号は見せない。番号を書かせると、4B のモデルは
番号を書くことに気を取られ、「[m2] に書かれている通りです」とだけ答えたり、メモを丸ごと写したりした。
どの行に基づく答えかは、ハーネスが ``guard.support`` で探して記録する。

渡す順番::

    system: 決まりごと（prompts/<mode>.md）→ メモ → 使える道具 → タスクの経過
    （これまでの手紙のやり取り。古い方から削る）
    user:   今の手紙
    user:   ページの本文（READ: で読んだ回だけ）

予算（入力に使ってよいトークン数）は、モデル設定の ``context_limit`` の 7 割と、
``context_limit`` から出力の上限を引いた値の、小さい方。Ollama は入力と出力を合わせて
文脈の長さに収めるので、出力の分を空けておく。8GB の Mac の Ollama の既定は 4k なので、
qwen3.5-4b のモデル設定は 4096 にしてある（Ollama を 8k にしたらモデル設定も 8192 にする）。

削る順番（予算を超えたとき）:

1. 決まりごと・常駐メモ・使える道具・今の手紙は削らない。これだけで超えたら ``ContextOverflowError``
2. ページの本文は、残りに収まる長さまで後ろを切る（「途中で切っています」と書き添える）
3. 普通と一時のメモは、残りの半分まで（``MEMO_SHARE``）。選び方の順番で入るだけ入れる
4. タスクの経過は新しい行から、残りの半分まで（``NOTES_SHARE``）
5. 道具の結果（``ToolNote``）は、手紙のやり取りより先に、残りいっぱいまで。入りきらなければ、どれも頭から同じ長さまで
   入れて、全部で何字のうち何字かを書き添える。いくつもあって短くなりすぎるなら、古い結果から丸ごと外す
6. これまでの手紙のやり取りは新しい組から、残りいっぱいまで
7. まだ残りがあれば、タスクの経過の古い行も足す

ページを読んだ回: 本文は会話の履歴にも記録にも残さない。履歴は手紙のファイル
（``history_from_letters``）から作るので、本文が履歴に入ることはない。記録では
``log.redact_page_bodies`` が ``name`` が ``page`` のメッセージを伏せる。
この回の MEMO を保存しないのは ``MemoryStore.propose(read_happened=True)`` が受け持つ。
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dekimai.config import Mode, ModelConfig
from dekimai.guard.one_sentence import shorten_self
from dekimai.mailbox import Letter, one_line
from dekimai.memory import (
    ALREADY_IN_MEMO,
    DEFAULT_MAX_CHARS,
    DEFAULT_MAX_LINES,
    MemoLine,
    Tier,
    parse_saved,
    select_memo_lines,
)
from dekimai.schema import memo_directive

BUDGET_RATIO = 0.7
"""文脈上限のうち、入力の組み立てに使ってよい割合。"""
MEMO_SHARE = 0.5
"""削らない部分を除いた残りのうち、普通と一時のメモに使ってよい割合。"""
NOTES_SHARE = 0.5
"""メモを入れた後の残りのうち、タスクの経過に先に使ってよい割合。"""
MESSAGE_OVERHEAD_TOKENS = 4
"""メッセージ 1 通ごとに、チャットの書式が足すトークン数の見積もり。"""
MIN_PAGE_CHARS = 200
"""ページの本文をこれより短くしか入れられないなら、入れずに止める。"""
MIN_RESULT_CHARS = 100
"""道具の結果をこれより短く切るくらいなら、古い結果を丸ごと外して、新しい結果を長く見せる。"""
MAX_ARGUMENT_CHARS = 200
"""道具の結果の頭に書く引数の、1 つあたりの長さの上限。``write_file`` の中身で場所を使い切らないため。"""

SENDER_LABELS: dict[str, str] = {"muse": "兄の Muse", "owner": "持ち主"}
"""手紙の差出人の呼び方。知らない差出人はそのまま書く。"""

MEMO_HEADER = "## あなたのメモ\nメモに無いことは断定しません。"
NOTES_HEADER = "## このタスクの経過"
NOTES_OMITTED = "（古い経過は省きました）"


class ContextOverflowError(ValueError):
    """削れない部分（決まりごと、常駐メモ、道具、今の手紙）だけで予算を超えたときに投げる。"""


def estimate_tokens(text: str) -> int:
    """トークン数のおおまかな見積もり。

    日本語は 1 文字 1 トークン前後、英数字は 4 文字 1 トークン前後として数える。
    実測（2026-12-21、qwen3.5:4b）: 窓口モードの決まり＋「こんにちは」で、見積もり 161 に対して
    API の入力トークン数は 125（チャットの書式の分を含む）。見積もりは多めに出るので、予算は安全側に倒れる。
    """
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    return (len(text) - ascii_chars) + ascii_chars // 4 + 1


def messages_tokens(messages: list[dict[str, Any]]) -> int:
    """messages 全体の見積もり。"""
    return sum(estimate_tokens(str(m.get("content", ""))) + MESSAGE_OVERHEAD_TOKENS for m in messages)


def render_memo(lines: list[Any]) -> str:
    """選んだメモを、モデルに渡す文にする。"""
    return "\n".join(f"- {x.text}" for x in lines)


def load_prompt(prompts_dir: Path, mode: Mode) -> str:
    """モードの決まりごと（prompts/<mode>.md）を読む。"""
    return (prompts_dir / f"{mode}.md").read_text(encoding="utf-8").strip()


def render_letter(letter: Letter) -> str:
    """手紙を、モデルに渡す 1 通分の文にする。"""
    who = SENDER_LABELS.get(letter.sender, letter.sender)
    sep = " " if who[-1:].isascii() else ""  # 「兄の Muse からの」「持ち主からの」
    return f"{who}{sep}からの手紙（{letter.kind}）:\n{letter.body.strip()}"


MEMO_SAVED = "（メモに書きました: {line}）"
MEMO_REFUSED = "（メモには書きませんでした: {why}）"
MEMO_LACKS = "（メモに入っていない言葉があります: {words}）"
"""手紙にはあるのに、保存したメモに無い言葉。足すと意味が変わるかもしれないので、知らせるだけにする。"""
MEMO_NOT_YET = "（メモにはまだ書いていません）"
"""メモを頼まれたのに 1 行も書かずに終わるとき、ハーネスが返事に足す文。「メモします。いつですか？」だけだと、書いたように読める。"""
SENDER_NOTE = "（注記: {note}）"
"""手紙の差出人の名乗りが合わないとき、ハーネスが返事の頭に付ける文。"""
RESULT_CUT = "（長いので、ここで切れています。全部で {total:,} 字のうち、見えているのは最初の {shown:,} 字だけです）"
"""道具の結果を切ったとき、その終わりに書く文。デキマイだけが見る。"""
READ_PART = "（長いので、{name} は全部で {total:,} 字のうち、最初の {shown:,} 字だけを読みました）"
READ_NONE = "（長いので、{name} は読めませんでした）"
PAGE_PART = "（長いので、ページは最初の {shown:,} 字だけを読みました）"
"""長いファイルやページを途中までしか見せなかったとき、ハーネスが返事の終わりに足す文。"""

WITHDRAWN = "（途中で止まってやり直したので、前の確認は取り下げました。確認番号: {ids}）"
"""やり直しで使わなかった確認があるとき、ハーネスが返事に足す文。"""
FAILED_LETTER = ("（{letter}は、処理の途中でエラーが起きて、{tries} 回やっても終わりませんでした。エラーの名前: {error}。"
                 "手紙は held/ の {file} に残してあります。原因を直してから in/ に戻すと、もう一度やります）")
"""何度やってもエラーで終わらない手紙を保留にしたとき、ハーネスが頼んだ人に出す文。"""


def _note_re(note: str) -> re.Pattern[str]:
    """ハーネスが 1 行で足した文を探す形。中身に「）」があっても、行の終わりまでを 1 つと見る。"""
    head, _, rest = note.partition("{")
    return re.compile(rf"^{re.escape(head)}" + (r"(.+?)）" if rest else "") + r"[ \t]*(?:\n|\Z)", re.M | re.S)


_SAVED_NOTE_RE, _REFUSED_NOTE_RE, _LACKS_RE, _NOT_YET_RE = map(_note_re, (MEMO_SAVED, MEMO_REFUSED, MEMO_LACKS, MEMO_NOT_YET))
_WITHDRAWN_RE = _note_re(WITHDRAWN)
_FAILED_LETTER_RE = re.compile(r"^（[^\n]*処理の途中でエラーが起きて、[^\n]*もう一度やります）[ \t]*(?:\n|\Z)", re.M)
_SENDER_NOTE_RE = re.compile(r"\A（注記: [^\n]*）\n")
_READ_PART_RE = re.compile(r"^（長いので、[^\n]*(?:最初の [\d,]+ 字だけを読みました|読めませんでした)）[ \t]*(?:\n|\Z)", re.M)


def as_written(body: str, memo: tuple[str, ...] = ()) -> str:
    """送った返事を、デキマイが書いた形に戻す。履歴はデキマイが次の返事を書くときの見本になる。

    メモに書いた分は、ハーネスが「（メモに書きました: 事実: …）」と書き換えて送っている。これをそのまま見せると、
    デキマイは ``MEMO:`` の行の代わりにこの文をまね、メモに残らないまま差し戻しになった（2026-12-27）。
    書けなかった、まだ書いていない、という文、長いファイルを途中まで読んだという文、前の確認を取り下げたという文、
    エラーで保留にしたという文、差出人の注記も、
    デキマイが書くものではないので外す。
    削除の確認待ちの文は残す。まだ消えていないことは、ほかでは伝わらない。
    送る手紙と、保存した手紙のファイルは変えない。

    ``memo`` は、手紙の頭の「メモに書いた」の行。本文には出ないので、``MEMO:`` の行に戻して後ろに足す。
    足さないと、メモを頼まれても行を書かない見本になる。
    """
    def back(m: re.Match[str]) -> str:
        proposal = parse_saved(m[1])
        return memo_directive(proposal) + "\n" if proposal else ""

    refused = _REFUSED_NOTE_RE.findall(body)
    in_body = {one_line(x) for x in _SAVED_NOTE_RE.findall(body)}
    proposals = [parse_saved(x) for x in memo if one_line(x) not in in_body]
    lines = [memo_directive(p) for p in proposals if p]
    text = _SENDER_NOTE_RE.sub("", body)
    for pattern, to in ((_SAVED_NOTE_RE, back), (_REFUSED_NOTE_RE, ""), (_LACKS_RE, ""), (_NOT_YET_RE, ""), (_READ_PART_RE, ""),
                        (_WITHDRAWN_RE, ""), (_FAILED_LETTER_RE, "")):
        text = pattern.sub(to, text)
    text = "\n".join([text.strip(), *lines])
    if not text.strip() and ALREADY_IN_MEMO in refused:
        return ALREADY_IN_MEMO + "。"
    return text.strip()


_DATED_ID_RE = re.compile(r"\d{8}(?!\d)")


def letter_order(letter: Letter) -> str:
    """手紙を古い順に並べるための値。日付で始まる番号はそのまま、ほかの番号（``0012``、``t1228…``）は書いた日時で並べる。

    番号の字だけで並べると、``t`` で始まる試しの手紙がいつまでも一番新しいことになり、履歴に居座る。
    """
    if _DATED_ID_RE.match(letter.id):
        return letter.id
    try:
        at = datetime.fromisoformat(letter.created_at)
    except ValueError:
        return letter.id
    return f"{at.astimezone() if at.tzinfo else at:%Y%m%d-%H%M%S}-{letter.id}"


def history_from_letters(received: list[Letter], replies: list[Letter], max_pairs: int = 6, *,
                         sender: str | None = None) -> list[dict[str, Any]]:
    """これまでの手紙のやり取りを、会話の履歴（messages）にする。

    ``sender`` を渡すと、その差出人の手紙と、それへの返事だけにする。持ち主がコンソールで何回か話しても
    兄の手紙が履歴から押し出されず、一方との話がもう一方への返事ににじまないように。

    ``received`` は届いた手紙（mailbox/done/）、``replies`` はデキマイの返事（mailbox/out/）。
    返事は ``reply_to`` で手紙と組にし、新しい ``max_pairs`` 組を古い順に並べる。
    1 通の手紙に返事が 2 通（窓口の受付と作業の返事）あれば、番号の大きい方を使う。
    返事は、ハーネスが足した文を除いて、デキマイが書いた形で見せる（``as_written``）。
    ページの本文は手紙のファイルに入らないので、ここから履歴に入ることはない。
    関西弁のような「家の言葉」は、この履歴から毎回にじみ出る。
    """
    reply_by_letter: dict[str, Letter] = {}
    for r in sorted(replies, key=lambda x: x.id):
        if r.reply_to:
            reply_by_letter[r.reply_to] = r
    theirs = [x for x in received if sender is None or x.sender == sender]
    pairs = sorted(theirs, key=letter_order)[-max_pairs:] if max_pairs > 0 else []
    messages: list[dict[str, Any]] = []
    for letter in pairs:
        messages.append({"role": "user", "content": render_letter(letter)})
        reply = reply_by_letter.get(letter.id)
        written = as_written(reply.body, reply.memo) if reply is not None else ""
        if written:
            messages.append({"role": "assistant", "content": written})
    return messages


def _split_history(history: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """履歴を「手紙＋返事」の組に分ける（組の途中で切らないため）。"""
    groups: list[list[dict[str, Any]]] = []
    for m in history:
        if m.get("role") == "user" or not groups:
            groups.append([m])
        else:
            groups[-1].append(m)
    return groups


@dataclass(frozen=True)
class ToolNote:
    """道具を 1 回呼んだ結果。タスクの経過の中で、これを 1 つの固まりとして扱う。"""

    name: str
    arguments: dict[str, Any]
    body: str
    total: int = 0
    """切る前の全体の字数。道具が切っていなければ ``body`` の長さと同じ（0 なら ``body`` から数える）。"""

    @property
    def total_chars(self) -> int:
        return max(self.total, len(self.body))

    @property
    def label(self) -> str:
        """返事に書く名前。ファイルなら場所、ほかは道具の名前。"""
        path = " ".join(str(self.arguments.get("path") or "").split())
        return path or f"{self.name} の結果"

    def render(self, limit: int | None = None) -> tuple[str, int]:
        """モデルに見せる文と、見せた字数。``limit`` 字を超える分は後ろを切り、行の途中ではなるべく切らない。"""
        shown = self.body
        if limit is not None and len(shown) > limit:
            shown = shown[:limit]
            line_end = shown.rfind("\n")
            if line_end >= limit // 2:  # 「2,040」が「2,0」になるような切れ方を避ける。改行の無い長い行はそのまま切る
                shown = shown[:line_end]
        args = {k: v if not isinstance(v, str) or len(v) <= MAX_ARGUMENT_CHARS else f"{v[:MAX_ARGUMENT_CHARS]}…（全部で {len(v):,} 字）"
                for k, v in self.arguments.items()}
        text = f"道具 {self.name} {json.dumps(args, ensure_ascii=False)} → {shown}"
        if len(shown) < self.total_chars:
            text += "\n" + RESULT_CUT.format(total=self.total_chars, shown=len(shown))
        return text, len(shown)


@dataclass(frozen=True)
class CutResult:
    """途中までしか見せなかった道具の結果。"""

    label: str
    shown: int
    total: int

    def reply_note(self) -> str:
        return (READ_PART if self.shown else READ_NONE).format(name=self.label, total=self.total, shown=self.shown)


def _fit_results(notes: list[ToolNote], fits: Any) -> list[tuple[str, int]]:
    """道具の結果を、``fits`` が真になる長さに収める。新しいものを残し、返すのは入った分だけ（古い順のまま）。"""
    for start in range(len(notes)):
        kept = notes[start:]
        whole = [n.render() for n in kept]
        if fits([t for t, _ in whole]):
            return whole
        lo, hi = 0, max(len(n.body) for n in kept)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            lo, hi = (mid, hi) if fits([n.render(mid)[0] for n in kept]) else (lo, mid - 1)
        if lo >= MIN_RESULT_CHARS:
            return [n.render(lo) for n in kept]
    return []


def _notes_cost(lines: list[str]) -> int:
    if not lines:
        return 0
    return estimate_tokens(NOTES_HEADER + "\n" + NOTES_OMITTED + "\n" + "\n".join(lines)) + 2


@dataclass
class BuiltContext:
    """組み立てた結果。記録と検査に使う。"""

    messages: list[dict[str, Any]]
    memo_lines: list[MemoLine]
    """渡したメモの行（根拠の行を探すのに使う）。"""
    estimated_tokens: int
    budget: int | None
    dropped_note_lines: int = 0
    """削ったタスクの経過の行数。"""
    dropped_history_pairs: int = 0
    """削った手紙のやり取りの組数。"""
    page_chars: int | None = None
    """渡したページの本文の字数（ページを読んでいない回は None）。"""
    page_cut: bool = False
    """予算に合わせてページの本文を切ったか。"""
    cut_results: list[CutResult] = field(default_factory=list)
    """途中までしか見せなかった（または外した）道具の結果。"""
    notes: list[str] = field(default_factory=list)
    """組み立てで起きたことの短いメモ（記録用）。"""

    @property
    def memo_ids(self) -> list[str]:
        return [x.id for x in self.memo_lines]


@dataclass
class ContextBuilder:
    model: ModelConfig
    prompts_dir: Path
    memory: Any
    """``dekimai.memory.MemoryStore``（``text()`` があればよい）。"""
    max_memo_lines: int = DEFAULT_MAX_LINES
    max_memo_chars: int = DEFAULT_MAX_CHARS
    preface: str = ""
    """決まりごとのすぐ後ろに足す、ハーネスからの短い事実（いまの頭の名前など）。"""

    @property
    def budget(self) -> int | None:
        """文脈上限の 7 割（モードを問わない上限）。"""
        if self.model.context_limit is None:
            return None
        return int(self.model.context_limit * BUDGET_RATIO)

    def budget_for(self, mode: Mode) -> int | None:
        """そのモードで入力に使ってよいトークン数。出力の上限の分を空ける。"""
        if self.model.context_limit is None:
            return None
        return min(int(self.model.context_limit * BUDGET_RATIO), self.model.context_limit - self.model.max_tokens_for(mode))

    def build(
        self,
        letter: Letter,
        mode: Mode,
        task_notes: str | list[str | ToolNote] = "",
        tools_text: str = "",
        history: list[dict[str, Any]] | None = None,
        page: Any = None,
    ) -> list[dict[str, Any]]:
        """モデルに渡す messages を作る。中身は ``build_with_report`` と同じ。"""
        return self.build_with_report(letter, mode, task_notes, tools_text, history, page).messages

    def build_with_report(
        self,
        letter: Letter,
        mode: Mode,
        task_notes: str | list[str | ToolNote] = "",
        tools_text: str = "",
        history: list[dict[str, Any]] | None = None,
        page: Any = None,
        condition: str = "",
        short_self: bool = False,
    ) -> BuiltContext:
        """モデルに渡す messages を作り、何を入れて何を削ったかも返す。

        ``page`` は ``reader.Page``（READ: で読んだ回だけ）。``history`` は ``history_from_letters`` の結果。
        ``task_notes`` は文か、文と ``ToolNote``（道具の結果）を起きた順に並べたもの。文は結果の後ろにまとめて置く。
        ``condition`` は今の手紙の下に添える文、``short_self`` は常駐メモのモデルの行を短くするか（``guard.one_sentence``）。
        どちらもこの 1 回に渡す文だけのことで、手紙と memo.md は変えない。
        """
        from dekimai.reader import Page, page_message

        budget = self.budget_for(mode)
        prompt = "\n\n".join(x for x in (load_prompt(self.prompts_dir, mode), self.preface.strip()) if x)
        memo_text = self.memory.text()
        letter_msg = {"role": "user", "content": render_letter(letter) + (f"\n\n{condition}" if condition else "")}
        tools_block = tools_text.strip()
        report_notes: list[str] = []

        def system_text(memo_lines: list[MemoLine], notes_lines: list[str], notes_omitted: bool) -> str:
            parts = [prompt]
            if memo_lines:
                parts.append(MEMO_HEADER + "\n" + render_memo(memo_lines))
            if tools_block:
                parts.append(tools_block)
            if notes_lines:
                head = NOTES_HEADER + ("\n" + NOTES_OMITTED if notes_omitted else "")
                parts.append(head + "\n" + "\n".join(notes_lines))
            return "\n\n".join(parts)

        def total(system: str, hist: list[dict[str, Any]], page_msg: dict[str, Any] | None) -> int:
            msgs = [{"role": "system", "content": system}, *hist, letter_msg]
            if page_msg is not None:
                msgs.append(page_msg)
            return messages_tokens(msgs)

        # 1. 削らない部分: 決まりごと、常駐メモ、道具、今の手紙
        resident = [
            x for x in select_memo_lines(memo_text, letter.body, max_lines=self.max_memo_lines, max_chars=0)
            if x.tier is Tier.RESIDENT
        ]
        fixed = total(system_text(shorten_self(resident) if short_self else resident, [], False), [], None)
        if budget is not None and fixed > budget:
            raise ContextOverflowError(
                f"決まりごと・常駐メモ・道具・今の手紙だけで約 {fixed} トークンあり、予算 {budget} を超えます。"
                "手紙を短くするか、常駐メモ（[!] の行）を減らしてください"
            )
        remaining = None if budget is None else budget - fixed

        # 2. ページの本文（残りに収まるまで後ろを切る）
        page_msg: dict[str, Any] | None = None
        page_chars: int | None = None
        page_cut = False
        if page is not None:
            text = page.text
            page_msg = page_message(page)
            if remaining is not None:
                need = estimate_tokens(page_msg["content"]) + MESSAGE_OVERHEAD_TOKENS
                if need > remaining:
                    head = estimate_tokens(page_message(Page(page.url, "", True))["content"]) + MESSAGE_OVERHEAD_TOKENS
                    room = remaining - head
                    # 見積もりが room に収まる一番長い切り口を二分探索で探す
                    lo, hi = 0, len(text)
                    while lo < hi:
                        mid = (lo + hi + 1) // 2
                        if estimate_tokens(text[:mid]) <= room:
                            lo = mid
                        else:
                            hi = mid - 1
                    cut = lo
                    if cut < MIN_PAGE_CHARS:
                        raise ContextOverflowError(
                            f"ページの本文を {MIN_PAGE_CHARS} 字も入れる余地がありません（残り約 {remaining} トークン）"
                        )
                    report_notes.append(f"ページの本文を {len(text)} 字から {cut} 字に切った")
                    text = text[:cut]
                    page_msg = page_message(Page(page.url, text, True))
                    page_cut = True
                remaining -= estimate_tokens(page_msg["content"]) + MESSAGE_OVERHEAD_TOKENS
            page_chars = len(text)

        # 3. 普通と一時のメモ（残りの半分まで）
        resident_chars = sum(len(x.raw) for x in resident)
        memo_room = self.max_memo_chars if remaining is None else min(self.max_memo_chars, int(remaining * MEMO_SHARE))
        memo_lines = select_memo_lines(
            memo_text, letter.body, max_lines=self.max_memo_lines, max_chars=resident_chars + max(0, memo_room)
        )
        if short_self:
            memo_lines = shorten_self(memo_lines)
        if remaining is not None:
            remaining = budget - total(system_text(memo_lines, [], False), [], page_msg)

        # 4〜6. タスクの経過と、これまでの手紙のやり取り
        given = [task_notes] if isinstance(task_notes, str) else task_notes
        note_lines = [ln for x in given if isinstance(x, str) for ln in x.strip().splitlines() if ln.strip()]
        results = [x for x in given if isinstance(x, ToolNote)]
        groups = _split_history(history or [])
        kept_notes: list[str] = []
        kept_groups: list[list[dict[str, Any]]] = []
        if remaining is None:
            kept_notes, kept_groups = note_lines, groups
            shown_results = [x.render() for x in results]
        else:
            notes_room = int(remaining * NOTES_SHARE)
            for ln in reversed(note_lines):
                if _notes_cost([ln, *kept_notes]) > notes_room:
                    break
                kept_notes.insert(0, ln)

            def fits(texts: list[str]) -> bool:
                return _notes_cost([*texts, *kept_notes]) <= remaining

            if not fits([x.render()[0] for x in results]):  # 入りきらないときは、同じ結果は新しい方だけにする
                results = [x for i, x in enumerate(results) if x not in results[i + 1:]]
            shown_results = _fit_results(results, fits)
            result_texts = [t for t, _ in shown_results]
            left = remaining - _notes_cost([*result_texts, *kept_notes])
            for g in reversed(groups):
                cost = messages_tokens(g)
                if cost > left:
                    break
                kept_groups.insert(0, g)
                left -= cost
            for ln in reversed(note_lines[: len(note_lines) - len(kept_notes)]):
                extra = _notes_cost([*result_texts, ln, *kept_notes]) - _notes_cost([*result_texts, *kept_notes])
                if extra > left:
                    break
                kept_notes.insert(0, ln)
                left -= extra

        dropped_notes = len(note_lines) - len(kept_notes)
        dropped_pairs = len(groups) - len(kept_groups)
        if dropped_notes:
            report_notes.append(f"タスクの経過を {dropped_notes} 行削った")
        gone = len(results) - len(shown_results)
        shown_chars = [0] * gone + [n for _, n in shown_results]
        # 「書きました」のような短い結果を外しただけなら、読めなかったとは言わない
        cut_results = [CutResult(x.label, n, x.total_chars) for x, n in zip(results, shown_chars)
                       if n < x.total_chars and (n or x.total_chars >= MIN_RESULT_CHARS)]
        for c in cut_results:
            report_notes.append(f"道具の結果（{c.label}）を {c.total} 字から {c.shown} 字に切った")
        if dropped_pairs:
            report_notes.append(f"手紙のやり取りを {dropped_pairs} 組削った")

        system = system_text(memo_lines, [*(t for t, _ in shown_results), *kept_notes], dropped_notes + gone > 0)
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system},
            *[m for g in kept_groups for m in g],
            letter_msg,
        ]
        if page_msg is not None:
            messages.append(page_msg)
        return BuiltContext(
            messages=messages,
            memo_lines=memo_lines,
            estimated_tokens=messages_tokens(messages),
            budget=budget,
            dropped_note_lines=dropped_notes + gone,
            dropped_history_pairs=dropped_pairs,
            page_chars=page_chars,
            page_cut=page_cut,
            cut_results=cut_results,
            notes=report_notes,
        )

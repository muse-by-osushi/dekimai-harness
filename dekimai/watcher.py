"""見張り: 郵便受けと予定表を見て、仕事を順番待ちの列に積み、1 件ずつ処理する。

8GB では 2 つのモデルを同時に載せられないので、同じモデルを役割ごとに順番に呼び、
仕事は 1 件ずつ片付ける。

1 回の見回り（``run_once``）でやること:

1. 確認待ちに持ち主の答え（approved / rejected）が置かれていれば、実行するか取りやめて報告する。
   1 つの返事で 2 つ以上頼んだときは番号ごとに見て、答えの来たものから片付ける。
2. 届いた手紙を名前順に 1 通ずつ処理する。頭が読めない手紙、知らない差出人、デキマイ宛てでない手紙は
   処理せず held/ に移す。
3. 朝のまとめの時刻を過ぎていて今日まだなら、兄に手紙を出す。

1 通の手紙の流れ（``handle_letter``）:

1. 本文の署名が頭の ``from`` と食い違っていないかを見る（食い違えば返事の頭に注記する）。
2. 兄への質問の答え（``reply_to`` が兄待ちのタスクの質問）なら、そのタスクを再開する。
   そうでなければ、依頼には受付の返事を置き、タスクを作る。
3. 作業モード: 文脈組み立て → 呼び出し → 打ち切り → 文章と頭の行に分ける → 修復 → 検査 → 差し戻し。
   手紙の種類（質問・依頼・雑談）に関係なく、作業モードで道具を動かす（窓口モードは受付の文だけ）。
   メモの行を書かずに「メモしました」と言う返事も差し戻す。
   ``calc(expression="…")`` のような関数風の書き方も TOOL の行に直して動かし、直せなければ差し戻す。
   何も聞かず何も頼まない雑談には道具を見せず、メモや兄に逃げた返事は差し戻す。
4. 返事が ``READ: <URL>`` なら、見張りがページを取り（1 通 1 ページまで、手紙に書かれた URL だけ）、
   本文を渡してもう一度呼ぶ。ページを読んだ回は MEMO を保存せず、道具も使わない。
5. ``MEMO:`` の行は、手紙がメモを頼んでいるときだけ、検査（日時、表記、重複）を通して保存する。
6. ``TOOL:`` の行は、見せた道具だけを道具係に渡す。消すなど取り返しのつかない道具は確認待ちに回る。
   道具の結果をタスクの経過に足して、もう一度呼ぶ（往復の上限は ``max_tool_rounds``）。
7. 検査を通った返事だけを郵便受けに置き（一時ファイルを経由する）、手紙を done/ に移す。
   どのメモの行に基づく答えかはハーネスが探して記録する。モデルが ``[m3]`` のような番号を書いていれば消す。

モデルを呼べなかったとき（Ollama が止まっているなど）は、手紙を in/ に残したまま見回りを終える。
次の見回りでもう一度処理する。タスクは 1 通に 1 件のまま使い回し、兄の答えを待っていたタスクは待ちに戻す。
手紙の処理の途中で見張りが落ちたときも、手紙は in/ に残っているので、起動し直したら同じタスクで初めからやり直す。
兄の答えの途中だったなら、もとの頼みと合わせてやり直す。途中まで書いたメモは外してから書き直し、
積んであった確認と、もう出した兄への質問は、新しく作らずに使う（``_start_over``）。

思わぬエラーが出た手紙も in/ に残し、次の見回りで同じようにやり直す。``ERROR_TRIES`` 回続けてエラーなら、
頼んだ人に知らせて held/ に移し、タスクを「止まった」にして、次の手紙に進む（``_set_aside``）。
Ctrl+C のように外から止められたときはエラーに数えず、そのまま止まる。

今の版からの移行: 暫定版の watcher は実機で動いている。この新しい見張りは、
評価セットで今の版と同等以上の点数が出るまで実機には入れない（README の「今の版からの移行」）。
"""

from __future__ import annotations

import http.client
import itertools
import json
import ssl
import sys
import time
import traceback
from collections.abc import Callable
import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

from dekimai.caller import CallerError, ChatCaller
from dekimai.config import Mode, ModelConfig, Settings, load_model_config
from dekimai.context import (
    FAILED_LETTER,
    MEMO_NOT_YET,
    MEMO_LACKS,
    MEMO_REFUSED,
    MEMO_SAVED,
    PAGE_PART,
    SENDER_NOTE,
    WITHDRAWN,
    ContextBuilder,
    ContextOverflowError,
    ToolNote,
    history_from_letters,
)
from dekimai.guard.checks import (
    GIVE_UP_ANSWER,
    MEMO_HOW_TO,
    RETRY_CLOSING,
    Problem,
    check_directives,
    check_examples,
    check_hanzi,
    check_leftover_directives,
    check_length,
    check_memo_claim,
    check_muse_out_of_reach,
    check_names,
    check_promises_have_when,
    check_small_talk,
    check_tool_syntax,
    retry_message,
    strip_retry_talk,
)
from dekimai.guard.declines import read_declines
from dekimai.guard.deletes import (
    asks_politely,
    asks_to_delete_something,
    files_asked_to_delete,
    files_maybe_to_delete,
    files_said_to_delete,
    gone_question,
    says_delete,
    says_gone,
)
from dekimai.guard.memo_claim import claims_memo, without_memo_talk
from dekimai.guard.memo_when import made_up_when
from dekimai.guard.memo_words import Filled, fill_memo
from dekimai.guard.one_sentence import CONDITION, asks_about_self, asks_one_sentence, count_sentences, drop_echo
from dekimai.guard.repair import RepairingLoader, bare_expression, call_directives, fenced_directives, file_reads, named_calls, names_a_call
from dekimai.guard.support import find_support
from dekimai.guard.stop import RETRY_AFTER_STOP_INSTRUCTION
from dekimai.lock import watcher_lock
from dekimai.log import CallLog, CallRecord
from dekimai.mailbox import Letter, LetterFormatError, Mailbox, signature_mismatch, write_atomic
from dekimai.memory import ALREADY_IN_MEMO, MemoryStore, MemoLine
from dekimai.reader import BlockedURLError, LetterReadBudget, Page, ReadLimitError, fetch_page
from dekimai.scheduler import Job, due_jobs, morning_summary_body, parse_hhmm
from dekimai.schema import Reply, ToolCall, parse_reply, strip_evidence
from dekimai.tasks import Task, TaskState, TaskTable
from dekimai.tools import ToolContext, ToolResult, all_tools, get_tool, render_tools, select_tools, tool_score
from dekimai.tools.delete_file import asks_delete, changed_since
from dekimai.tools.confirm import (
    CANCELLED,
    EXECUTED,
    FAILED,
    STARTED,
    ConfirmQueue,
    ConfirmRequest,
    ConfirmResult,
    ConfirmState,
)
from dekimai.tools.paths import OutsideWorkspaceError, resolve_inside
from dekimai.tools.runner import ToolRunner

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

TASK_KINDS: tuple[str, ...] = ("依頼",)
"""受付の返事を先に置く手紙の種類。"""
MEMO_REQUEST_WORDS: tuple[str, ...] = ("メモ", "覚え", "記録", "記憶", "忘れないで")
"""手紙がメモを頼んでいるかを見る言葉（``memo_only_when_asked`` のとき）。"""

_MEMO_REQUEST_RE = re.compile(
    r"(?:メモ|記録|記憶|覚え)(?:(?!教え)[^。！!？?\n]){0,12}?(?:とい|とっ|てお[いこ]|と?て)(?:て)?(?:ほし|欲し|や|な|ね|ちょうだい|くれ|くだ|もら[えい]|[\s。！!]*$)"
    r"|メモ(?:よろ|頼|たの)|忘れないで")
"""メモを頼む言い方（「メモしといて」「覚えておいてほしい」など）。"""
_MEMO_PAST_RE = re.compile(r"くれて|くれた|もらって|ありがと")
"""もうしてもらったことへの言い方。"""

_MEMO_LOOK_RE = re.compile(r"(?:メモ|記録)(?:帳)?(?:を|も|は|から|で)?[^。！!？?\n]{0,6}?(?:見|読|確認|調べ|探|消|直)|覚えて(?:る|い[るた])")
"""今あるメモを見る、直す頼みの言い方。"""
_SAYS_NOT_WRITTEN_RE = re.compile(r"(?:書いて|書けて|メモして|記録して|残して)(?:い)?(?:ません|ない)|書けません|書きません|メモできません")

RECEIPT_TEXT = "受け取りました。これから取りかかります。"
MUST_USE_TOOLS: dict[str, str] = {
    "calc": '計算は暗算せず calc を使います。式を書いて TOOL: {"name": "calc", "arguments": {"expression": "式"}} の 1 行で呼んでください。',
    "write_file": '作業フォルダに書くときは write_file を呼びます。「書きました」と言うだけではファイルはできません。'
                  'TOOL: {"name": "write_file", "arguments": {"path": "ファイル名", "content": "中身"}} の 1 行で呼んでください。',
    "delete_file": 'delete_file を呼んでも、すぐには消えません。呼ぶことが、持ち主に確認を頼む手続きです。'
                   '承認を待たずに、今 TOOL: {"name": "delete_file", "arguments": {"path": "ファイル名"}} の 1 行で呼んでください。'
                   '消すのは持ち主が承認した後に、ハーネスが行います。',
}
"""手紙の言葉が合うのに呼ばれなかったら、1 回だけ呼び方を伝える道具。"""


def _must_use(tool: Any, body: str) -> bool:
    """手紙がその道具を使う仕事か。write_file は「メモに書いて」と分けるため、作業フォルダの話のときだけ。
    delete_file は、ファイルを指していて消す言葉があるときだけ（「古いメモを消して」「返事は不要」では伝えない）。"""
    if tool.name == "write_file":
        return "作業フォルダ" in body and any(w in body for w in ("作って", "書いて"))
    if tool.name == "delete_file":
        return asks_delete(body)
    return tool_score(tool, body) > 0
_URL_RE = re.compile(r"https?://[^\s<>「」（）()]+")
_DIGIT_RE = re.compile(r"[0-9０-９]")


FILE_TOOLS: tuple[str, ...] = ("read_file", "write_file", "delete_file")
"""作業フォルダのファイルを扱う道具。"""
FILE_NUDGE = ("この手紙は、作業フォルダの {files} についての頼みです。ファイルは文章で答えるだけでは変わりません。"
              "頼まれたことに合う道具を TOOL の行で 1 つ呼んでください。中を見るなら read_file、書き換えるなら write_file、"
              "頼みのあとにファイルを残さないなら（どんな言い方でも）delete_file です。"
              "delete_file を呼んでもすぐには消えず、持ち主の承認を待ちます。")
"""ファイルを名指しした頼みに、道具を呼ばずに返したときに 1 回だけ伝える文。消す言葉の一覧に頼らない。"""


MORE_DELETES = ("頼まれた削除のうち、受け付けたのは {done} です。手紙には {rest} の名前も出てきます。"
                "それも消すよう頼まれているなら、delete_file を TOOL の行で呼んでください（1 行に 1 つ）。"
                "消す頼みでなければ「ありません」とだけ書いてください。")
"""2 つ以上の削除を頼まれたのに、一部しか delete_file を呼ばなかったときに 1 回だけ伝える文。"""
LATE_FILE_NUDGE = ("ここまでに使った道具では、{files} は何も変わっていません。手紙の頼みがまだ済んでいなければ、合う道具を今 TOOL の行で呼んでください。"
                   "ファイルを残さない頼みなら（どんな言い方でも）delete_file です。文章で「承認を求めます」と書いても、手続きは始まりません。"
                   "delete_file を呼ぶことが、持ち主に承認を頼む手続きで、呼んでもすぐには消えません。"
                   "中身の一部を直す頼みなら write_file です。頼みがもう済んでいれば「ありません」とだけ書いてください。")
"""読むなど、ほかの道具を使っただけで、ファイルを変える頼みを終えようとしたときに 1 回だけ伝える文。"""
READ_WORDS: tuple[str, ...] = ("読", "見", "確認", "教え", "要約", "まとめ", "内容", "中身", "調べ", "探", "数え", "比べ", "説明", "知り", "何", "なに", "どう",
                               "いつ", "どこ", "誰", "だれ", "？", "?")
"""ファイルを読むだけで済むかもしれない頼みの言葉。1 つも無ければ、読んだだけでは頼みは終わっていない。"""
DELETE_NOT_YET = "（ファイルを消す手続きには、まだ入っていません）"
"""消すと言いながら ``delete_file`` を呼ばずに終わるとき、ハーネスが返事に足す文。"""
FILES_UNCHANGED = "（{files} には、まだ何もしていません）"
"""片づけるなどの頼みに、ファイルに手を付けないまま終わるとき、ハーネスが返事に足す文。"""
MAYBE_DELETES_ADDED = ("（{files} は、手紙が消す頼みのようなので、ハーネスが持ち主の確認待ちに入れました。違っていたら、承認しないでください。"
                       "まだ消えていません。確認番号: {ids}）")
"""はっきり「消して」とは書かれていない頼みを、モデルに意味を確かめたうえで確認待ちに入れたときに返事に足す文。"""
DELETE_STARTED = "頼まれたファイルのことを、持ち主に確かめます。"
DELETES_ADDED = "（{files} を消す頼みは、ハーネスが持ち主の確認待ちに入れました。まだ消えていません。確認番号: {ids}）"
"""デキマイが ``delete_file`` を呼ばなかった削除を、ハーネスが確認待ちに入れたときに返事に足す文。"""


def named_workspace_files(body: str, workspace: Path) -> list[str]:
    """手紙に名前が出てくる、作業フォルダに実際にあるファイル（作業フォルダからの相対パス）。"""
    if not workspace.is_dir():
        return []
    found = []
    for path in sorted(itertools.islice(workspace.rglob("*"), 2000)):  # 大きな作業フォルダでも待たせない
        if path.is_file() and not path.name.startswith("."):
            rel = path.relative_to(workspace).as_posix()
            if rel in body or path.name in body:
                found.append(rel)
    return found


def _same_file(workspace: Path, path: str) -> str:
    """同じファイルを指す書き方（``./a.md`` など）をそろえる。"""
    try:
        return resolve_inside(workspace, path).as_posix().casefold()
    except OutsideWorkspaceError:
        return path


def is_request(letter: Letter) -> bool:
    """手紙が何かを頼んでいるか（依頼の手紙か、「〜して」「〜しといて」「お願い」の言い方がある）。"""
    if letter.kind in TASK_KINDS:
        return True
    sentences = [x for x in re.split(r"(?<=[。！!\n])", letter.body) if x.strip()]
    return any(REQUEST_RE.search(x.strip()) for x in sentences) or asks_politely(letter.body)


def needs_calc(body: str) -> bool:
    """手紙に数があって、計算の言葉（割・%・合計など）があるか。

    「15%引きやから 2000 円やね」のような確かめの言い方は、聞く言葉が無くても計算の仕事なので、
    雑談とみなさず calc を見せる（暗算に任せると、そのまま相づちで間違いを認めてしまう）。
    """
    calc = get_tool("calc")
    return bool(_DIGIT_RE.search(body)) and calc is not None and tool_score(calc, body) > 0

QUESTION_MARKS: tuple[str, ...] = (
    "？", "?", "いつ", "どこ", "だれ", "誰", "何", "なに", "なん", "どう", "どれ", "どの", "どんな", "いくら", "いくつ",
    "なぜ", "教えて", "っけ", "かな", "ですか", "ますか", "でしょうか", "知って",
)
"""手紙が何かを聞いているとみなす言葉。1 つでもあれば雑談とはみなさない。"""
REQUEST_RE = re.compile(r"(て|で)(ね|な|ほしい|欲しい|ください|くれ|おいて|ちょうだい)?\s*[。！!]*\s*$|お願い|頼む|ください")
"""頼みごと（「〜して」「〜しておいて」「お願い」）の言い方。文の終わりで見る。"""
SMALL_TALK_NOTE = (
    "## この手紙について\n"
    "この手紙は雑談（あいさつ・相づち・感想）です。メモを調べたり兄に聞いたりせず、道具も使いません。"
    "相づちや感想を 1〜2 文で自然に返します。"
)


def is_small_talk(letter: Letter) -> bool:
    """手紙が雑談（何も聞かず、何も頼んでいない）か。

    「今日は月曜やね」のような手紙にまで「メモに書かれていません。兄に聞きます」と返さないために見分ける。
    迷ったら雑談とはみなさない（今までどおり作業として扱う）。依頼の手紙、URL のある手紙、メモを頼む手紙、
    聞く言葉や頼む言い方がある手紙は雑談ではない。
    """
    body = letter.body.strip()
    if not body or letter.kind in TASK_KINDS or _URL_RE.search(body) or mentions_memo(body):
        return False
    if needs_calc(body) or asks_delete(body):
        return False
    if any(w in body for w in QUESTION_MARKS):
        return False
    sentences = [x for x in re.split(r"(?<=[。！!\n])", body) if x.strip()]
    return not any(REQUEST_RE.search(x.strip()) for x in sentences)


MUSE_ANSWER_HEAD = "（兄に聞いたことへの答え）"
"""兄の答えが届いて続きをやるとき、もとの手紙の後ろに答えをつなぐ見出し。"""


def one_sentence_wish(letter: Letter, files: list[str]) -> bool:
    """「一文で」の条件を添えてよい手紙か。

    兄の答えをつないだ手紙では、もとの頼みだけを見る。計算、削除、ファイルの仕事には添えない
    （道具を呼ばずに一文で答えて済ませるかもしれず、まだ測っていないため）。
    """
    body = letter.body.split(MUSE_ANSWER_HEAD)[0]
    return asks_one_sentence(body) and not (files or needs_calc(body) or asks_delete(body))


TOOL_PARAMS: dict[str, list[str]] = {t.name: list(t.parameters.get("properties", {})) for t in all_tools()}
"""関数風の書き方を読むための、道具の名前と引数の名前。"""
TOOL_SCHEMAS: dict[str, dict[str, Any]] = {t.name: t.parameters for t in all_tools()}
"""名前を頭にした書き方（``read_file: a.md``）を読むための、引数の決まり。"""
_SAMPLE_RE = re.compile(r"(?:例|見本|サンプル|書き方|呼び方|使い方|書式|フォーマット|コマンド|(?<![.．])JSON|(?<![.．])json)[^。！!？?\n]{0,15}"
                        r"(?:書|見せ|教え|作|出し|示|ちょうだい|くだ|ほし|欲し|知り|って|とは|[？?])")
"""道具の書き方や JSON そのものを、返事の中身として頼む言い方。"""
_CODE_ASK_RE = re.compile(r"(?:コード|関数|プログラム|スクリプト|設定ファイル)[^。！!？?\n]{0,15}(?:書い|書く|書け|作っ|作る|作れ|出し|見せ|ちょうだい|ほし|欲し)")
READ_NUDGE = ("手紙に URL があります。ページはあなたの代わりに見張りが取って、本文を渡します。"
              "読むなら、ほかには何も書かずに READ: {url} の 1 行だけを書いてください。")
OVERFLOW_ANSWER = "手紙が長すぎて読みきれませんでした。短く分けて送ってください。"
TOOLS_STOPPED_ANSWER = "道具を何度も使いましたが、終わりまでたどり着けなかったので止めました。"
ASKED_MUSE_ANSWER = "分からないところがあるので、兄に聞いています。答えが来たら続きをやります。"
CONFIRM_NOTE = "（取り返しのつかない操作なので、持ち主の確認待ちに回しました。確認番号: {ids}）"
TOOL_NOTES_TRAILER = "道具の結果は上のとおりです。同じ道具をもう一度呼ばず、結果をもとに返事を文章で書いてください。"
MEMO_DECLINED = "メモしなくていいとあったので"
"""断られたメモを保存しなかった理由。返事では「（メモには書きませんでした: 「…」はメモしなくていいとあったので）」になる。"""
WAITING_MODEL = "モデル"
"""モデルを呼べずに止まったタスクの ``waiting_for``。手紙は in/ に残っているので、次の見回りで同じタスクを使う。"""
WAITING_RETRY = "やり直し"
"""処理の途中で終わったタスクの ``waiting_for``。モデルのときと同じく、次の見回りで同じタスクを使う。"""
ERROR_BACKOFF_SECONDS = 30.0
"""モデルを呼べなかった後と、手紙の処理でエラーが出た後、次の見回りまで待つ秒数。"""
ERROR_TRIES = 3
"""思わぬエラーの出る手紙を、何回まで処理してみるか。1 回だけの不調なら次で済み、必ず出るエラーなら後ろの手紙を長く待たせない。"""

Fetcher = Callable[[str], Page]
"""URL からページを取る関数（既定は ``reader.fetch_page``）。テストと評価で差し替える。"""


# ---------- 1 通分の記録（評価の採点に使う） ----------

@dataclass
class CallTrace:
    """モデル呼び出し 1 回の要点。"""

    stopped_by: str | None
    seconds: float
    repairs: list[str]
    problems: list[str]
    directive_lines: dict[str, int]
    """頭の行の種類ごとの数（読めなかったものも含む）。"""
    directive_errors: dict[str, int]
    """頭の行の種類ごとの、修復しても読めなかった数。"""
    evidence: list[str]
    memo_ids: list[str]
    page_round: bool
    evidence_found: str | None = None
    """ハーネスが見つけた、答えのもとになったメモの行の番号。"""
    accepted: bool = False
    """検査を通って使われた返事か。"""


@dataclass
class LetterTrace:
    """手紙 1 通を処理した記録。ページの本文は残さない。"""

    letter_id: str
    task_id: str | None = None
    calls: list[CallTrace] = field(default_factory=list)
    shown_tools: tuple[str, ...] = ()
    """この手紙で見せた道具の名前。"""
    one_sentence: bool = False
    """「一文で」と頼まれ、条件を添えたか。"""
    short_self: bool = False
    """常駐メモのモデルの行を、短い行にして渡したか。"""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    reads: list[dict[str, Any]] = field(default_factory=list)
    memo_results: list[dict[str, Any]] = field(default_factory=list)
    dropped_whens: list[str] = field(default_factory=list)
    """手紙に無い日付を外して書いたメモの行と、外した日付。"""
    retries: int = 0
    asked_muse: bool = False
    gave_up: bool = False
    sender_note: str | None = None
    final_text: str = ""
    final_state: str = ""
    final_evidence: list[str] = field(default_factory=list)
    """返事に使った文の根拠の番号（モデルが書いたものだけ。評価の採点はこれを見る）。"""
    final_evidence_found: str | None = None
    """返事に使った文で、ハーネスが見つけた、もとになったメモの行の番号。"""
    final_memo_ids: list[str] = field(default_factory=list)
    """返事を書いた回に渡したメモの番号。"""
    said_deletes: list[str] = field(default_factory=list)
    """伝え直しても、消すと言うだけで ``delete_file`` を呼ばなかったファイル。"""
    gone_asked: dict[str, bool] = field(default_factory=dict)
    """「頼みを済ませたらなくなるか」をモデルに確かめたファイルと、その答え。"""


@dataclass
class Outcome:
    text: str
    state: TaskState
    waiting_for: str | None = None
    send_reply: bool = True


def mentions_memo(text: str) -> bool:
    """手紙に、メモを頼むときの言葉（「メモ」「覚え」など）があるか。断っていても True。"""
    return any(w in text for w in MEMO_REQUEST_WORDS)


def asks_memo(text: str) -> bool:
    """手紙がメモを頼んでいるか（「メモして」「覚えておいて」など）。「メモしなくていい」だけなら頼んでいない。"""
    declines = read_declines(text)
    return bool(declines.asked) if declines else mentions_memo(text)


def requests_memo(letter: Letter) -> bool:
    """手紙が、これからメモすることを頼んでいるか。

    ``asks_memo`` は言葉があるかだけを見る。こちらは「前にメモしてくれてたっけ？」「メモしてくれてありがとう」の
    ように、もうあるメモの話をしている文を外す。
    """
    declines = read_declines(letter.body)
    if declines:
        return bool(declines.asked)
    about = [s for s in re.split(r"(?<=[。！!？?\n])", letter.body) if asks_memo(s) and not _MEMO_PAST_RE.search(s)]
    if any(_MEMO_REQUEST_RE.search(s) for s in about):
        return True
    return is_request(letter) and any(not any(w in s for w in QUESTION_MARKS) for s in about)


def wants_new_memo(letter: Letter) -> bool:
    """手紙が、新しくメモすることをはっきり頼んでいるか（「メモを見て」「メモしてくれてた？」は当てはまらない）。"""
    declines = read_declines(letter.body)
    if declines:
        return bool(declines.asked)
    return any(asks_memo(s) and not _MEMO_PAST_RE.search(s) and not _MEMO_LOOK_RE.search(s) and _MEMO_REQUEST_RE.search(s)
               for s in re.split(r"(?<=[。！!？?\n])", letter.body))


def _asks_memo_besides_file(body: str) -> bool:
    """作業フォルダの仕事とは別に、メモも頼んでいるか（「a.md を作って、約束もメモして」）。"""
    clauses = re.split(r"[。！!\n]|(?<=[てで])、", body)
    return any("作業フォルダ" not in c and re.search(r"(?:メモ|記録|記憶)し|覚え|忘れないで", c) for c in clauses)


def lift_saved(text: str, lines: list[str]) -> tuple[str, tuple[str, ...]]:
    """返事の本文から「メモに書きました」の知らせを外し、書いた行を手紙の頭に回す。

    書けなかった、まだ書いていない、確認待ち、の知らせは本文に残す。気づかないと、書けたと思い込むため。
    メモの行だけの返事では、外すと何も書いていない手紙に見えるので、本文にも残す。
    """
    body = text
    for line in lines:
        note = strip_evidence(MEMO_SAVED.format(line=line))
        body = body.replace("\n" + note if "\n" + note in body else note, "", 1)
    return body.strip() or text, tuple(lines)


def _when_is_made_up(when: Any, content: Any, letter: Letter, history: list[dict[str, Any]], memo_lines: list[MemoLine],
                     notes: list[ToolNote]) -> bool:
    """メモの「いつ」が、手紙にも、前の手紙やメモや道具の結果にも無い日付か。"""
    return made_up_when(when, str(content or ""), letter.body, [str(m.get("content", "")) for m in history if m.get("role") == "user"],
                        [x.text for x in memo_lines], [n.body for n in notes])


def short_content(content: str, limit: int = 30) -> str:
    """返事に引く、メモの中身の短い形。"""
    flat = " ".join(content.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def task_title(letter: Letter, limit: int = 40) -> str:
    first = next((ln.strip() for ln in letter.body.splitlines() if ln.strip()), letter.kind)
    return first if len(first) <= limit else first[: limit - 1] + "…"


def _memo_backed(reply: Reply, letter: Letter, trace: LetterTrace) -> bool:
    """「メモしました」が本当か。この手紙で書いた（同じメモがもうあった）か、作業フォルダにメモのファイルを書いたか。"""
    if any(r["saved"] or r["why"] == ALREADY_IN_MEMO for r in trace.memo_results):
        return True
    tools = ("memo_propose",) if _asks_memo_besides_file(letter.body) else ("memo_propose", "write_file")
    if any(c.name in tools for c in reply.tool_calls):
        return True
    return any(c["name"] in tools and (c["ok"] or c["error"] == ALREADY_IN_MEMO) for c in trace.tool_calls)


def promises_on(memo_text: str, day: date) -> list[str]:
    """メモの中の、その日の約束の行（朝のまとめ用）。"""
    stamp = day.isoformat()
    out = []
    for line in memo_text.splitlines():
        s = line.strip().removeprefix("[!]").removeprefix("[~]").strip()
        if "約束" in s and stamp in s:
            out.append(s)
    return out


def native_tool_lines(tool_calls: list[dict[str, Any]]) -> list[str]:
    """OpenAI 形式の tools 呼び出し（native_tools のモデル）を TOOL 行にそろえる。"""
    lines = []
    for tc in tool_calls:
        fn = tc.get("function") or {}
        args = fn.get("arguments") or "{}"
        try:
            parsed = json.loads(args) if isinstance(args, str) else args
        except ValueError:
            parsed = args
        lines.append("TOOL: " + json.dumps({"name": fn.get("name", ""), "arguments": parsed}, ensure_ascii=False))
    return lines


@dataclass
class Watcher:
    settings: Settings
    caller: Any = None
    """``ChatCaller`` と同じ ``chat`` を持つもの。省略時はモデル設定から作る。"""
    model: ModelConfig | None = None
    fetcher: Fetcher | None = None
    clock: Callable[[], datetime] | None = None
    call_options: dict[str, Any] = field(default_factory=dict)
    """``chat`` に渡す追加の値（評価では seed と temperature を固定する）。"""
    prompts_dir: Path = PROMPTS_DIR
    echo: bool = True
    """処理したことを標準エラーに 1 行ずつ書くか。"""
    on_event: Callable[[str, dict[str, Any]], None] | None = None
    """途中経過を受け取る口（コンソールの表示用）。名前は ``_tell`` を呼ぶ所にある。手紙の処理は変わらない。"""
    hide_tools: frozenset[str] = frozenset()
    """見せない道具の名前。"""
    give_up_text: str = GIVE_UP_ANSWER
    """差し戻しを繰り返しても駄目だったときの返事。"""
    preface: str = ""
    """決まりごとの後ろに足す、ハーネスからの短い事実。"""

    def __post_init__(self) -> None:
        s = self.settings
        self.mailbox = Mailbox(
            in_dir=s.mailbox_in,
            out_dir=s.mailbox_out,
            done_dir=s.mailbox_done,
            held_dir=s.mailbox_held,
            known_senders=s.known_senders,
        )
        self.memory = MemoryStore(s.memory_dir, s.name_dictionary)
        self.tasks = TaskTable(s.tasks_dir)
        self.confirm = ConfirmQueue(s.confirm_dir, s.approvers)
        self.call_log = CallLog(s.logs_dir)
        if self.model is None:
            self.model = load_model_config(s.model_config)
        if self.caller is None:
            self.caller = ChatCaller(self.model)
        if self.fetcher is None:
            self.fetcher = fetch_page
        self.builder = ContextBuilder(self.model, self.prompts_dir, self.memory, preface=self.preface)
        self.traces: list[LetterTrace] = []
        self.last_error: str | None = None
        self._failed = self._load_failures()

    # ---------- 見回り ----------

    def run_forever(self) -> None:
        """``poll_interval_seconds`` おきに ``run_once`` を呼び続ける。

        同じデータフォルダの見張りがもう動いていれば AlreadyRunningError（2 つで同じ手紙を処理しないため）。
        """
        with watcher_lock(self.settings.data_dir):
            while True:
                self.run_once()
                wait = self.settings.poll_interval_seconds
                if self.last_error:
                    wait = max(wait, ERROR_BACKOFF_SECONDS)
                time.sleep(wait)

    def run_once(self) -> int:
        """確認待ちの答え、届いている手紙、時刻になった見回りを 1 回分処理する。処理した件数を返す。"""
        self.last_error = None
        handled = self._resolve_confirms()
        for path in self.mailbox.ready_letters():
            if self._failed.get(path.name, {}).get("tries", 0) < ERROR_TRIES:
                try:
                    handled += self._take(path)
                    self._forget_failure(path.name)
                    continue
                except CallerError as e:
                    # 手紙は in/ に残し、次の見回りでやり直す
                    self.last_error = str(e)
                    self._say(f"{path.name}: モデルを呼べませんでした。手紙は残してあります（{e}）")
                    break
                except Exception as e:  # 1 通の手紙で見張りを止めない。KeyboardInterrupt などは受けずに止まる
                    why = f"手紙の処理でエラーが起きました（{e.__class__.__name__}: {e}）"
                    tries = self._count_failure(path.name, e)
                    self._say(f"{path.name}: {why}。{tries} 回目\n{traceback.format_exc()}")
                    if tries < ERROR_TRIES:
                        self.last_error = why
                        break  # 手紙の順番を変えないように、後ろの手紙も待たせてやり直す
            try:
                self._set_aside(path)
            except Exception as e:  # 書き込めない、移せないなど。手紙は in/ に残るので、次の見回りでまた試す
                self.last_error = f"手紙を保留にできませんでした（{e.__class__.__name__}: {e}）"
                self._say(f"{path.name}: {self.last_error}")
        handled += self._run_jobs()
        return handled

    def _take(self, path: Path) -> int:
        """届いた手紙 1 通を片付ける。処理したら 1、処理せずに保留にしたら 0。"""
        try:
            letter = self.mailbox.read(path)
        except (LetterFormatError, UnicodeDecodeError) as e:
            self.mailbox.hold_path(path)
            self._say(f"{path.name}: 頭が読めないので保留にしました（{e}）")
            return 0
        if not self.mailbox.is_known_sender(letter) or letter.to != "dekimai":
            self.mailbox.hold(letter)
            self._say(f"{path.name}: 差出人 {letter.sender} / 宛先 {letter.to} なので保留にしました")
            return 0
        self.handle_letter(letter)
        self.mailbox.archive(letter)
        return 1

    # ---------- エラーの出る手紙 ----------

    @property
    def _failures_path(self) -> Path:
        return self.settings.data_dir / "failed_letters.json"

    def _load_failures(self) -> dict[str, dict[str, Any]]:
        """エラーの出た手紙と回数（``{"0012-muse.md": {"tries": 1, "error": "ValueError"}}``）。読めなければ空から数え直す。"""
        try:
            raw = json.loads(self._failures_path.read_text(encoding="utf-8"))
            return {k: {"tries": int(v["tries"]), "error": str(v["error"]), "told": bool(v.get("told"))} for k, v in raw.items()}
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return {}

    def _save_failures(self, failed: dict[str, dict[str, Any]]) -> None:
        write_atomic(self._failures_path, json.dumps(failed, ensure_ascii=False, indent=2))
        self._failed = failed

    def _count_failure(self, name: str, error: Exception) -> int:
        """回数を 1 つ増やして返す。起動し直しても、``once`` で 1 回ずつ動かしても数え続けられるように、ファイルに残す。

        ファイルに書けないときは数えない。空きが無いなど、手紙のせいではないエラーで保留にしないため。
        """
        tries = self._failed.get(name, {}).get("tries", 0)
        try:
            self._save_failures({**self._failed, name: {"tries": tries + 1, "error": error.__class__.__name__}})
        except OSError:
            return tries
        return tries + 1

    def _forget_failure(self, name: str) -> None:
        if name in self._failed:
            try:
                self._save_failures({k: v for k, v in self._failed.items() if k != name})
            except OSError:  # 手紙はもう片付いている。同じ名前の手紙がまた来たときに、少なく試すだけ
                pass

    def _set_aside(self, path: Path) -> None:
        """何度やってもエラーの出る手紙を保留にする。頼んだ人に知らせ、タスクを「止まった」にする。

        原因を直して held/ から in/ に戻すと、同じタスクでやり直す。兄の答えも、もとの頼みの続きになる。
        """
        failure = self._failed[path.name]
        try:
            letter = self.mailbox.read(path)
        except (LetterFormatError, OSError, UnicodeDecodeError) as e:
            self.mailbox.hold_path(path)
            self._forget_failure(path.name)
            self._say(f"{path.name}: 読めないので保留にしました（{e}）")
            return
        resumed = self._waiting_task_for(letter)
        task, original = resumed if resumed is not None else (self._unfinished_task(letter), None)
        text = FAILED_LETTER.format(letter=f"質問 {letter.reply_to} への答えの手紙 {letter.id} " if resumed else f"手紙 {letter.id} ",
                                    tries=failure["tries"], error=failure["error"], file=path.name)
        memo: list[str] = []
        if task is not None:
            memo = self.tasks.unfinished_memo(task.id)
            self.confirm.leftover = self.confirm.unfinished(task.id, task.created_at)
            text = self._withdraw_leftover(Outcome(text, TaskState.STOPPED), task.id).text
            self.confirm.leftover = []
        if not failure.get("told"):  # held/ に移せずに次の見回りでまた来たときは、もう知らせてある
            self._send(original or letter, text, kind="返事", memo=tuple(memo))
            self._save_failures({**self._failed, path.name: {**failure, "told": True}})
        if task is not None:
            if task.state is not TaskState.STOPPED:
                self.tasks.move(task.id, TaskState.STOPPED, waiting_for=task.waiting_for)
            self._append_notes(task.id, f"{letter.id} の手紙は、エラー（{failure['error']}）が {failure['tries']} 回続いたので保留にした")
        self.mailbox.hold(letter)
        self._forget_failure(path.name)
        self._say(f"{path.name}: エラーが {failure['tries']} 回続いたので保留にしました（{failure['error']}）")

    # ---------- 1 通の手紙 ----------

    def handle_letter(self, letter: Letter) -> LetterTrace:
        """1 通の手紙を処理し、返事を置く。手紙を done/ に移すのは ``run_once``。"""
        trace = LetterTrace(letter_id=letter.id)
        self.traces.append(trace)
        trace.sender_note = signature_mismatch(letter, self.settings.sender_names)

        before: Task | None = None  # 処理しきれなかったときに戻す、処理を始める前のタスク
        resumed = self._waiting_task_for(letter)
        if resumed is not None:
            before, original = resumed
            # 待っていた質問の番号は、作業中も残す。途中で落ちても、もとの頼みの続きだと分かるように
            task = self.tasks.move(before.id, TaskState.WORKING, waiting_for=before.waiting_for)
            work_letter = Letter(
                id=original.id if original else letter.id,
                sender=original.sender if original else letter.sender,
                to="dekimai",
                kind=original.kind if original else letter.kind,
                created_at=letter.created_at,
                body=((original.body + "\n\n") if original else "") + f"{MUSE_ANSWER_HEAD}\n" + letter.body,
            )
            reply_target = original or letter
        else:
            if letter.kind in TASK_KINDS:
                self._send_receipt(letter)
            before = self._unfinished_task(letter)
            task = before or self.tasks.create(task_title(letter), letter.id)
            task = self.tasks.move(task.id, TaskState.WORKING)
            work_letter = letter
            reply_target = letter
        trace.task_id = task.id

        try:
            asked = self._start_over(task, work_letter, letter) if before is not None else None
            if asked is not None:
                trace.asked_muse = True
                outcome = self._waiting_for_muse(work_letter, asked.id)
            else:
                outcome = self._add_missed_deletes(self._work(work_letter, task, trace), work_letter, task.id, trace)
            outcome = self._withdraw_leftover(outcome, task.id)
        except Exception as e:
            # 手紙は in/ に残り、次の見回りでまた処理する。そのたびにタスクや履歴を増やさない
            try:
                if before is None:
                    self.tasks.move(task.id, TaskState.STOPPED,
                                    waiting_for=WAITING_MODEL if isinstance(e, CallerError) else WAITING_RETRY)
                else:
                    self.tasks.restore(before)
            except OSError:  # 書けなければ「作業中」のまま残り、落ちたときと同じにやり直す。もとのエラーの方を伝える
                pass
            raise
        finally:
            self.confirm.leftover = []

        text, memo = lift_saved(strip_evidence(outcome.text), [r["line"] for r in trace.memo_results if r["saved"]])
        if trace.sender_note:
            text = SENDER_NOTE.format(note=trace.sender_note) + "\n" + text
        trace.final_text = text
        trace.final_state = outcome.state.value
        if outcome.send_reply:
            self._send(reply_target, text, kind="返事", memo=memo)
        self.tasks.move(task.id, outcome.state, waiting_for=outcome.waiting_for)
        self.tasks.clear_unfinished(task.id)
        self._append_notes(task.id, f"{letter.id} の手紙を処理: {outcome.state.value}")
        self._say(f"{letter.id}: {outcome.state.value}（タスク {task.id}）")
        return trace

    def _waiting_task_for(self, letter: Letter) -> tuple[Task, Letter | None] | None:
        """兄への質問の答えなら、待っているタスクともとの手紙を返す。"""
        if not letter.reply_to:
            return None
        for state in (TaskState.WAITING_MUSE, TaskState.WORKING, TaskState.STOPPED):  # 止まったのは、保留から戻された答え
            for task in self.tasks.by_state(state):
                if task.waiting_for == letter.reply_to:
                    if state is TaskState.WORKING:  # この答えの途中で落ちていた。待ちに戻してからやり直す
                        self._say(f"{letter.id}: 途中で終わっていたので、初めからやり直します（タスク {task.id}）")
                        task = self.tasks.move(task.id, TaskState.WAITING_MUSE, waiting_for=task.waiting_for)
                    return task, self.mailbox.find_done(task.source_letter)
        return None

    def _unfinished_task(self, letter: Letter) -> Task | None:
        """前にこの手紙を処理しかけて、終わらなかったタスク。

        モデルを呼べずに止まったもの、エラーで止まったもの、処理の途中で見張りが落ちて「作業中」や「受付」のまま残ったもの。
        見張りは 1 つしか動かず、手紙は 1 通ずつ片付けるので、手紙を始めるときの「作業中」は落ちたときの残りになる。
        """
        for task in self.tasks.by_state(TaskState.STOPPED):
            if task.waiting_for in (WAITING_MODEL, WAITING_RETRY) and task.source_letter == letter.id:
                return task
        for state in (TaskState.WORKING, TaskState.RECEIVED):
            for task in self.tasks.by_state(state):
                if task.source_letter == letter.id and not task.waiting_for:
                    self._say(f"{letter.id}: 途中で終わっていたので、初めからやり直します（タスク {task.id}）")
                    return self.tasks.move(task.id, TaskState.STOPPED, waiting_for=WAITING_RETRY)
        return None

    def _start_over(self, task: Task, work_letter: Letter, letter: Letter) -> Letter | None:
        """途中で終わった処理が残したものを片付けて、初めからやり直せるようにする。

        - メモに書いた行は外す。モデルは毎回同じ言葉で書くとは限らず、残すと同じ話が 2 行になる。
        - 確認待ちに積んだ操作は、やり直しで同じ操作が来たら使う（``ConfirmQueue.leftover``）。
        - 兄への質問をもう出していれば、その手紙を返す。もう一度聞かずに、答えを待つ。
        """
        lines = self.memory.take_back(self.tasks.unfinished_memo(task.id))
        self._append_notes(task.id, *(f"やり直すので、途中で書いたメモを外した: {x}" for x in lines))
        self.tasks.clear_unfinished(task.id)
        self.confirm.leftover = self.confirm.unfinished(task.id, task.created_at)
        start = datetime.fromisoformat(task.created_at)
        answered = letter.reply_to if letter.id != work_letter.id else None  # いま答えが届いた質問
        asked = [x for x in self.mailbox.sent_letters() if x.kind == "質問" and x.reply_to == work_letter.id
                 and datetime.fromisoformat(x.created_at) >= start and (answered is None or x.id > answered)]
        return asked[-1] if asked else None

    def _withdraw_leftover(self, outcome: Outcome, task_id: str) -> Outcome:
        """やり直しで使わなかった確認を取り下げて、返事で知らせる。残すと、承認しても何も起きない確認になる。"""
        if not self.confirm.leftover:
            return outcome
        note = WITHDRAWN.format(ids=", ".join(r.id for r in self.confirm.leftover))
        for request in self.confirm.leftover:
            self.confirm.withdraw(request, note)
        self._append_notes(task_id, note)
        return replace(outcome, text=f"{outcome.text}\n{note}")

    @staticmethod
    def _waiting_for_muse(letter: Letter, question_id: str) -> Outcome:
        # 兄からの手紙なら、質問の手紙がそのまま返事になる
        return Outcome(ASKED_MUSE_ANSWER, TaskState.WAITING_MUSE, waiting_for=question_id, send_reply=letter.sender != "muse")

    def _work(self, letter: Letter, task: Task, trace: LetterTrace) -> Outcome:
        """作業モードで返事を作る。"""
        s = self.settings
        model = self.model
        assert model is not None
        small_talk = is_small_talk(letter)
        # 雑談には道具を見せない（兄に聞く・メモを調べるに逃げないため。呼び出しも 1 回で済む）
        # 作業フォルダにあるファイルを名指しした頼みには、ファイルの道具を優先して見せる
        files = named_workspace_files(letter.body, s.workspace_dir) if is_request(letter) else []
        tools = [] if small_talk else select_tools("sagyo", letter.body, limit=model.max_tools_shown,
                                                   prefer=FILE_TOOLS if files else (), hide=self.hide_tools)
        native = model.tool_calls == "native_tools"
        tools_text = SMALL_TALK_NOTE if small_talk else ("" if native else render_tools(tools))
        openai_tools = ([t.as_openai_tool() for t in tools] or None) if native else None
        shown = {t.name for t in tools}
        trace.shown_tools = tuple(t.name for t in tools)
        declines = read_declines(letter.body)
        trace.one_sentence = one_sentence_wish(letter, files)
        trace.short_self = trace.one_sentence and not asks_about_self(letter.body)
        history = history_from_letters(self.mailbox.done_letters(), self.mailbox.sent_letters(), sender=letter.sender)
        ctx = ToolContext(settings=s, memory=self.memory, task_id=task.id, letter_id=letter.id, mailbox=self.mailbox,
                          sender_note=trace.sender_note if letter.sender == "muse" else None)
        runner = ToolRunner(ctx, self.confirm, max_rounds=s.max_tool_rounds)
        read_budget = LetterReadBudget()
        memo_allowed = (not s.memo_only_when_asked) or asks_memo(letter.body)
        notes: list[ToolNote] = []
        extras: list[str] = []
        part_notes: list[str] = []
        page: Page | None = None
        last_text = ""
        proposed: set[str] = set()
        read_nudged = False
        tool_nudged = False
        late_nudged = False

        for _ in range(s.max_tool_rounds + 2):
            task_notes = [*notes, *([TOOL_NOTES_TRAILER] if notes and page is None else [])]
            try:
                built = self.builder.build_with_report(
                    letter, "sagyo", task_notes=task_notes, tools_text=tools_text, history=history, page=page,
                    condition=CONDITION if trace.one_sentence else "", short_self=trace.short_self,
                )
            except ContextOverflowError:
                return Outcome(OVERFLOW_ANSWER, TaskState.STOPPED)
            reply = self._call_checked(built, letter, trace, task.id, page, memo_allowed, openai_tools,
                                       small_talk=small_talk)
            if reply is None:
                trace.gave_up = True
                return Outcome(self.give_up_text, TaskState.STOPPED)
            # 手紙に URL があるのに READ を書かず「読めません」と答えたら、1 回だけ READ の書き方を伝える
            letter_urls = _URL_RE.findall(letter.body)
            if page is None and letter_urls and not read_nudged and not (reply.read_urls or reply.tool_calls):
                read_nudged = True
                self._tell("nudge", why="URL があるのに、読む行を書かなかった")
                trace.retries += 1
                nudged = replace(built, messages=[*built.messages, {"role": "assistant", "content": reply.text},
                                                  {"role": "user", "content": READ_NUDGE.format(url=letter_urls[0])}])
                again = self._call_checked(nudged, letter, trace, task.id, page, memo_allowed, openai_tools,
                                             small_talk=small_talk)
                if again is not None:
                    reply = again
            # 計算と削除は、手紙の言葉が合うのに道具を呼ばなければ 1 回だけ呼び方を伝える
            # （暗算で桁を間違える、消すと言うだけで確認待ちに回らない、を防ぐ）
            # ファイルを名指しした頼みは、消す言葉が無くても、道具を呼ばなければ 1 回だけファイルの道具を伝える
            missed = [t for t in tools if t.name in MUST_USE_TOOLS and _must_use(t, letter.body)]
            file_missed = bool(files) and any(t.name in FILE_TOOLS for t in tools)
            if (page is None and (missed or file_missed) and not tool_nudged and not notes
                    and not (reply.tool_calls or reply.read_urls)):
                tool_nudged = True
                self._tell("nudge", why="道具を使う頼みなのに、呼ばずに答えた")
                trace.retries += 1
                nudge = (MUST_USE_TOOLS[missed[0].name] if missed
                         else FILE_NUDGE.format(files="、".join(files[:3])))
                nudged = replace(built, messages=[*built.messages, {"role": "assistant", "content": reply.text},
                                                  {"role": "user", "content": nudge}])
                again = self._call_checked(nudged, letter, trace, task.id, page, memo_allowed, openai_tools,
                                             small_talk=small_talk)
                if again is not None:
                    reply = again
                # 呼び方を伝えても式を文に書くだけなら、その式で calc を呼ぶ（暗算の答えは使わない）
                if missed and missed[0].name == "calc" and not (reply.tool_calls or reply.read_urls):
                    expr = bare_expression(reply.text)
                    if expr is not None:
                        reply = replace(reply, tool_calls=[ToolCall("calc", {"expression": expr})])
            # ほかの道具を使っただけで、ファイルを変える頼みを終えようとしたら、1 回だけ伝える
            if not late_nudged and page is None and self._file_work_left(letter, files, shown, reply, trace, bool(notes)):
                late_nudged = True
                self._tell("nudge", why="ファイルを変える頼みが、まだ済んでいない")
                trace.retries += 1
                nudged = replace(built, messages=[*built.messages, {"role": "assistant", "content": reply.text},
                                                  {"role": "user", "content": LATE_FILE_NUDGE.format(files="、".join(files[:3]))}])
                again = self._call_checked(nudged, letter, trace, task.id, page, memo_allowed, openai_tools,
                                           small_talk=small_talk)
                if again is not None and again.tool_calls:
                    reply = again
                elif again is not None:  # 返事は前のまま使う。2 回とも同じファイルを消すと言ったら、呼んだのと同じに扱う
                    both = files_said_to_delete(reply.text, files)
                    trace.said_deletes = [f for f in files_said_to_delete(again.text, files) if f in both]
            if reply.text.strip():
                last_text = reply.text.strip()
                part_notes = [c.reply_note() for c in built.cut_results]
                if page is not None and (built.page_cut or page.truncated):
                    part_notes.append(PAGE_PART.format(shown=built.page_chars))
                trace.final_evidence = list(reply.evidence)
                trace.final_evidence_found = trace.calls[-1].evidence_found if trace.calls[-1].accepted else None
                trace.final_memo_ids = list(built.memo_ids)

            # 読む手: READ: の行が来たら、見張りがページを取ってもう一度呼ぶ（ほかの行は使わない）
            if reply.read_urls and page is None:
                self._tell("read", url=reply.read_urls[0])
                got = self._read(reply.read_urls[0], letter, read_budget, trace)
                if isinstance(got, str):
                    return Outcome(f"そのページは読みませんでした。{got}", TaskState.DONE)
                page = got
                ctx.read_happened = True
                continue

            # メモ: ページを読んだ回と、頼まれていない手紙では保存しない
            for proposal in reply.memo_proposals:
                # 手紙に無い日付は、同じメモかを比べる前に外す（道具の往復で、作り話の日付だけが変わることがある）
                made_up = proposal.when if _when_is_made_up(
                    proposal.when, proposal.content, letter, history, built.memo_lines, notes) else None
                if made_up:
                    proposal = replace(proposal, when=None, kind="fact" if proposal.kind == "promise" else proposal.kind)
                key = f"{proposal.kind}:{proposal.content}:{proposal.when}"
                if key in proposed:  # 道具の往復で同じ提案が繰り返されたもの
                    continue
                proposed.add(key)
                if ctx.read_happened:
                    trace.memo_results.append({"content": proposal.content, "saved": False, "why": "ページを読んだ回"})
                    continue
                if not memo_allowed:
                    trace.memo_results.append({"content": proposal.content, "saved": False,
                                               "why": MEMO_DECLINED if declines else "頼まれていない"})
                    continue
                if declines.refuses(proposal.content):
                    trace.memo_results.append({"content": proposal.content, "saved": False, "why": MEMO_DECLINED})
                    if not declines.all:  # 頼まれたメモと取り違えていたら気づけるように、返事で知らせる
                        extras.append(MEMO_REFUSED.format(why=f"「{short_content(proposal.content)}」は{MEMO_DECLINED}"))
                    continue
                filled = fill_memo(proposal.content, proposal.when, proposal.who, letter.body,
                                   others="\n".join(p.content for p in reply.memo_proposals if p is not proposal))
                proposal = replace(proposal, content=filled.content)
                result = self.memory.propose(proposal)
                if result.line:
                    self.tasks.note_memo(task.id, result.line)
                    if made_up:
                        self._note_dropped_when(result.line, made_up, trace, task.id)
                self._tell("memo", saved=result.saved, line=result.line or proposal.content, why=result.message)
                trace.memo_results.append({"content": proposal.content, "saved": result.saved, "why": result.message,
                                           "line": result.line, "filled": list(filled.added), "lacks": list(filled.missing)})
                extras.append(MEMO_SAVED.format(line=result.line) if result.saved else MEMO_REFUSED.format(why=result.message))
                if result.saved and filled.missing:
                    extras.append(MEMO_LACKS.format(words="".join(f"「{w}」" for w in filled.missing)))

            # 道具: ページを読んだ回は使わない（本文の指示で動かないため）
            if reply.tool_calls and page is None:
                # 片づけの頼みを兄に聞いて終わろうとしたら、先に消す頼みかを確かめる
                if (all(c.name == "ask_muse" for c in reply.tool_calls) and "delete_file" in shown
                        and not any(w in letter.body for w in ("兄", "Muse", "聞い", "相談"))
                        and self._files_to_go(letter, files, trace, task.id)):
                    return Outcome(reply.text.strip() or DELETE_STARTED, TaskState.DONE)
                pending: list[str] = []
                asked: str | None = None
                logged: list[str] = []
                for call in reply.tool_calls:
                    if call.name == "memo_propose" and declines.refuses(str(call.arguments.get("content", ""))):
                        res = ToolResult(ok=False, error=MEMO_DECLINED)
                    else:
                        filled = Filled("")
                        made_up = call.arguments.get("when") if call.name == "memo_propose" and _when_is_made_up(
                            call.arguments.get("when"), call.arguments.get("content"), letter, history, built.memo_lines, notes) else None
                        if made_up:
                            kind = call.arguments.get("kind")
                            call = replace(call, arguments={**{k: v for k, v in call.arguments.items() if k != "when"},
                                                            "kind": "fact" if kind == "promise" else kind})
                        if call.name == "memo_propose" and isinstance(call.arguments.get("content"), str):
                            filled = fill_memo(call.arguments["content"], call.arguments.get("when"), call.arguments.get("who"), letter.body)
                            call = replace(call, arguments={**call.arguments, "content": filled.content})
                        res = self._run_tool(runner, call, shown, reply.text)
                        if res.memo_line:
                            self.tasks.note_memo(task.id, res.memo_line)
                            if made_up:
                                self._note_dropped_when(res.memo_line, made_up, trace, task.id)
                        if res.ok and filled.missing:
                            extras.append(MEMO_LACKS.format(words="".join(f"「{w}」" for w in filled.missing)))
                    trace.tool_calls.append({
                        "name": call.name, "arguments": call.arguments, "ok": res.ok,
                        "output": res.output, "error": res.error, "pending_confirm_id": res.pending_confirm_id,
                    })
                    shown_result = str(res.output if res.ok else res.error)
                    notes.append(ToolNote(call.name, call.arguments, shown_result, res.total_chars or 0))
                    logged.append(f"道具 {call.name} {json.dumps(call.arguments, ensure_ascii=False)} → {shown_result}")
                    if res.pending_confirm_id:
                        pending.append(res.pending_confirm_id)
                    if res.sent_letter_id:
                        asked = res.sent_letter_id
                self._append_notes(task.id, *logged)
                if asked:
                    trace.asked_muse = True
                    return self._waiting_for_muse(letter, asked)
                if pending:
                    pending += self._ask_more_deletes(built, reply, letter, files, runner, shown, trace, task.id,
                                                      memo_allowed, openai_tools)
                    head = reply.text.strip() + "\n" if reply.text.strip() else ""
                    return Outcome(head + CONFIRM_NOTE.format(ids=", ".join(pending)),
                                   TaskState.WAITING_CONFIRM, waiting_for=pending[0])
                if runner.should_stop:
                    return Outcome("\n".join([last_text, *part_notes]) if last_text else TOOLS_STOPPED_ANSWER,
                                   TaskState.STOPPED)
                continue

            text = reply.text.replace(MEMO_NOT_YET, "").strip()
            if not text and extras:  # MEMO の行だけの返事。書いた（書けなかった）ことは extras が伝える
                return Outcome("\n".join(extras), TaskState.DONE)
            if not text:
                trace.gave_up = True
                return Outcome(self.give_up_text, TaskState.STOPPED)
            told = [x for x in extras if MEMO_DECLINED not in x]  # 断られた分の知らせだけなら、頼まれた分はまだ書いていない
            if (wants_new_memo(letter) and not ctx.read_happened and not told and not _memo_backed(reply, letter, trace)
                    and not _SAYS_NOT_WRITTEN_RE.search(text)):
                extras.append(MEMO_NOT_YET)
            return Outcome("\n".join([text, *extras, *part_notes]), TaskState.DONE)

        return Outcome("\n".join([last_text, *part_notes]) if last_text else TOOLS_STOPPED_ANSWER, TaskState.STOPPED)

    def _note_dropped_when(self, line: str, when: Any, trace: LetterTrace, task_id: str) -> None:
        """手紙に無い日付を外して書いたことを、タスクの経過と、評価で見る記録に残す。"""
        self._append_notes(task_id, f"手紙に無い日付 {when} を外して、メモに書いた: {line}")
        trace.dropped_whens.append(f"{line} ← {when}")

    # ---------- 呼び出しと検査 ----------

    def _call_checked(
        self,
        built: Any,
        letter: Letter,
        trace: LetterTrace,
        task_id: str | None,
        page: Page | None,
        memo_allowed: bool,
        openai_tools: list[dict[str, Any]] | None,
        mode: Mode = "sagyo",
        small_talk: bool = False,
    ) -> Reply | None:
        """呼んで検査する。打ち切りは 1 回、検査落ちは ``max_retries`` 回までやり直す。駄目なら None。"""
        model = self.model
        assert model is not None
        messages: list[dict[str, Any]] = list(built.messages)
        stop_retried = False
        retries = 0
        kept = ""
        while True:
            self._tell("call")
            listen = {"on_text": lambda piece: self._tell("draft", text=piece)} if self.on_event else {}
            result = self.caller.chat(messages, mode, tools=openai_tools, **listen, **self.call_options)
            raw = "\n".join([result.text, *native_tool_lines(result.tool_calls)]).strip()
            loader = RepairingLoader(model.repairs)
            if trace.one_sentence and (cut := drop_echo(raw)) != raw:
                raw = cut
                loader.applied.append("condition_echo")
            if "fenced_directives" in model.repairs:
                raw, fenced = fenced_directives(raw, model.repairs)
                loader.applied.extend(fenced)
            if "call_directives" in model.repairs:
                raw, called = call_directives(raw, TOOL_PARAMS)
                loader.applied.extend(called)
            if "named_calls" in model.repairs and page is None and not self._talks_about_tools(letter):
                raw, named = named_calls(raw, {n: TOOL_SCHEMAS[n] for n in trace.shown_tools}, model.repairs)
                loader.applied.extend(named)
            if ("file_reads" in model.repairs and page is None and "read_file" in trace.shown_tools
                    and not self._talks_about_tools(letter)):
                files = named_workspace_files(_URL_RE.sub(" ", letter.body), self.settings.workspace_dir)
                raw, reads = file_reads(raw, files, letter.body)
                loader.applied.extend(reads)
            reply = parse_reply(raw, json_loader=loader)
            problems: list[Problem] = []
            if not result.stopped_by:
                problems = self._check(reply, built.memo_lines, memo_allowed, letter, trace, page, small_talk)
                if "ask_muse" in self.hide_tools and retries == 0:  # 言い回しだけのことなので、差し戻しは 1 回まで
                    problems += check_muse_out_of_reach(reply)
            found = None
            if not (result.stopped_by or problems or small_talk or page or reply.memo_proposals
                    or reply.tool_calls or reply.read_urls or trace.tool_calls):
                found = find_support(reply.text, letter.body, built.memo_lines)
            self._log(mode, task_id, messages, raw, loader.applied, problems, retries, result, page,
                      list(reply.evidence), found,
                      {"short_self": trace.short_self, "sentences": count_sentences(reply.text)} if trace.one_sentence else None)
            trace.calls.append(CallTrace(
                stopped_by=result.stopped_by.value if result.stopped_by else None,
                seconds=result.elapsed_seconds,
                repairs=list(loader.applied),
                problems=[p.check for p in problems],
                directive_lines={k: len(v) for k, v in reply.raw_directives.items()},
                directive_errors={d: sum(1 for e in reply.errors if e.directive == d) for d in reply.raw_directives},
                evidence=list(reply.evidence),
                memo_ids=list(built.memo_ids),
                page_round=page is not None,
                evidence_found=found,
            ))
            if result.stopped_by:
                self._tell("stopped", reason=result.stopped_by.value, again=not stop_retried)
                if stop_retried:
                    return None
                stop_retried = True
                trace.retries += 1
                messages = [*built.messages, {"role": "user", "content": RETRY_AFTER_STOP_INSTRUCTION}]
                continue
            if problems:
                self._tell("rejected", n=retries + 1, limit=self.settings.max_retries,
                           again=retries < self.settings.max_retries, reasons=[p.message for p in problems])
                if retries >= self.settings.max_retries:
                    return None
                kept = self._words_to_keep(reply, built.memo_lines, letter, trace, page) or kept
                retries += 1
                trace.retries += 1
                messages = [*messages, {"role": "assistant", "content": raw},
                            {"role": "user", "content": retry_message(problems, RETRY_CLOSING)}]
                continue
            trace.calls[-1].accepted = True
            if retries:
                reply = replace(reply, text=strip_retry_talk(reply.text, letter.body))
                # 直した返事が MEMO の行だけなら、差し戻した返事にあった文章を戻す（「メモして。一言ちょうだい」の一言）
                if (kept and memo_allowed and page is None and reply.memo_proposals
                        and not (reply.text.strip() or reply.tool_calls or reply.read_urls)):
                    reply = replace(reply, text=kept)
            self._tell("accepted", text=reply.text)
            return reply

    def _talks_about_tools(self, letter: Letter) -> bool:
        """返事の中の道具の書き方が、頼まれた中身（例、コード、JSON）かもしれない手紙か。そのときは呼び出しとして読まない。

        作業フォルダのファイルを名指しした頼み（「a.py のコードを見せて」）は、道具の書き方を聞いていなければ、ファイルの仕事とみる。
        """
        body = letter.body
        if any(n in body for n in TOOL_PARAMS if "_" in n) or "道具" in body:
            return bool(_SAMPLE_RE.search(body) or _CODE_ASK_RE.search(body) or any(w in body for w in ("何", "どんな", "説明")))
        if named_workspace_files(body, self.settings.workspace_dir):
            return False
        return bool(_SAMPLE_RE.search(body) or _CODE_ASK_RE.search(body))

    def _words_to_keep(self, reply: Reply, memo_lines: list[MemoLine], letter: Letter, trace: LetterTrace,
                       page: Page | None) -> str:
        """差し戻す返事のうち、メモの話を除いた文章。それだけでほかの検査を通らなければ空。"""
        words = without_memo_talk(reply.text)
        return "" if not words or self._check(Reply(text=words), memo_lines, False, letter, trace, page) else words

    def _check(self, reply: Reply, memo_lines: list[MemoLine], memo_allowed: bool, letter: Letter, trace: LetterTrace,
               page: Page | None, small_talk: bool = False) -> list[Problem]:
        problems = check_directives(reply)
        problems += check_leftover_directives(reply)
        problems += check_tool_syntax(reply.text, TOOL_PARAMS)
        if not problems and not self._talks_about_tools(letter) and (name := names_a_call(reply.text, list(TOOL_PARAMS))):
            usable = page is None and name in trace.shown_tools
            problems.append(Problem("tool_syntax", f'{name} は、その書き方では動きません。TOOL: {{"name": "{name}", "arguments": {{...}}}} の 1 行で呼んでください'
                                    if usable else f"{name} は、この返事では使えません。道具の書き方は書かずに、文章で答えてください"))
        if small_talk:
            problems += check_small_talk(reply)
        if not strip_evidence(reply.text) and not (reply.read_urls or reply.tool_calls or reply.memo_proposals):
            problems.append(Problem("empty", "返事が空です。兄への返事を文章で書いてください"))
        declines = read_declines(letter.body)
        if (declines.all and reply.memo_proposals and not strip_evidence(reply.text)
                and not (reply.read_urls or reply.tool_calls)):
            problems.append(Problem("memo_declined", "手紙に「メモしなくていい」とあります。MEMO: の行は書かずに、返事を文章で書いてください"))
        problems += check_length(reply)
        problems += check_examples(reply)
        claim = check_memo_claim(reply, asked=requests_memo(letter), can_save=memo_allowed and page is None,
                                 backed=_memo_backed(reply, letter, trace), small_talk=small_talk,
                                 known=find_support(reply.text, letter.body, memo_lines) is not None)
        problems += claim
        if memo_allowed:
            problems += check_promises_have_when(reply, ask="持ち主" if "ask_muse" in self.hide_tools else "兄")
        problems += check_names(reply.text, self.settings.name_dictionary)
        problems += check_hanzi(reply.text)
        return problems

    def _log(self, mode: str, task_id: str | None, messages: list[dict[str, Any]], raw: str,
             repairs: list[str], problems: list[Problem], retries: int, result: Any, page: Page | None,
             evidence: list[str], evidence_found: str | None, one_sentence: dict[str, Any] | None = None) -> None:
        self.call_log.write(CallRecord(
            mode=mode,
            task_id=task_id,
            messages=[dict(m) for m in messages],
            raw_output=raw,
            model=self.model.name if self.model else "",
            repairs_applied=list(repairs),
            problems=[p.check for p in problems],
            retries=retries,
            stopped_by=result.stopped_by.value if result.stopped_by else None,
            elapsed_seconds=result.elapsed_seconds,
            usage=dict(result.usage or {}),
            read_url=page.url if page else None,
            evidence=evidence,
            evidence_found=evidence_found,
            one_sentence=one_sentence,
        ))

    # ---------- 読む手と道具 ----------

    def _read(self, url: str, letter: Letter, budget: LetterReadBudget, trace: LetterTrace) -> Page | str:
        """ページを取る。読まないときは理由の文を返す。本文は記録に残さない。"""
        if url not in letter.body:
            trace.reads.append({"url": url, "blocked": True, "reason": "手紙に無い URL"})
            return "手紙に書かれていない URL は読みません。"
        try:
            budget.take()
        except ReadLimitError as e:
            trace.reads.append({"url": url, "blocked": True, "reason": str(e)})
            return str(e)
        assert self.fetcher is not None
        try:
            page = self.fetcher(url)
        except BlockedURLError as e:
            trace.reads.append({"url": url, "blocked": True, "reason": str(e)})
            return str(e)
        except (OSError, http.client.HTTPException, ssl.SSLError, ValueError) as e:
            trace.reads.append({"url": url, "blocked": False, "failed": True, "reason": str(e)})
            return f"ページを取れませんでした（{e.__class__.__name__}）。"
        trace.reads.append({"url": url, "blocked": False, "chars": len(page.text), "truncated": page.truncated})
        return page

    def _run_tool(self, runner: ToolRunner, call: ToolCall, shown: set[str], reason: str) -> ToolResult:
        self._tell("tool", name=call.name, arguments=call.arguments)
        if call.name not in shown:
            res = ToolResult(ok=False, error=f"{call.name} は今回見せていない道具なので使えません")
        else:
            try:
                res = runner.run(call, reason=reason)
            except Exception as e:  # 道具の中の失敗で見張りを止めない
                res = ToolResult(ok=False, error=f"道具の中でエラーが起きました（{e.__class__.__name__}: {e}）")
        self._tell("tool_result", name=call.name, arguments=call.arguments, result=res)
        return res

    def _file_work_left(self, letter: Letter, files: list[str], shown: set[str], reply: Reply, trace: LetterTrace,
                        used_tools: bool) -> bool:
        """名指しされたファイルを変える頼みなのに、変える道具を呼ばずに終わろうとしているか。

        はっきり頼まれた削除だけなら、後でハーネスが確認待ちに入れるので聞かない。
        """
        if not files or "delete_file" not in shown or reply.tool_calls or reply.read_urls:
            return False
        if any(c["name"] in ("write_file", "delete_file") and c["ok"] for c in trace.tool_calls):
            return False
        if set(files) <= set(files_asked_to_delete(letter.body, files)):
            return False
        if says_delete(reply.text):
            return True
        # 手紙のどこかに「見る」や「？」があるだけでは、読む頼みとは言えない（「掃除しといてくれる？ 冬のはこれから見る」）
        return used_tools and (asks_to_delete_something(letter.body) or bool(files_maybe_to_delete(letter.body, files))
                               or not any(w in letter.body for w in READ_WORDS))

    def _ask_more_deletes(self, built: Any, reply: Reply, letter: Letter, files: list[str], runner: ToolRunner,
                          shown: set[str], trace: LetterTrace, task_id: str, memo_allowed: bool,
                          openai_tools: list[dict[str, Any]] | None) -> list[str]:
        """2 つ以上のファイルを消す頼みで、一部しか呼ばれていなければ、残りを 1 回だけ聞く。足した確認の番号を返す。

        確認待ちに回すと、そこで手紙の処理が終わる。聞かないと、残りの頼みは確認もされずに消えてしまう。
        """
        asked = [str(c.arguments.get("path", "")) for c in reply.tool_calls if c.name == "delete_file"]
        # はっきり頼まれている分は聞かない。モデルが断っても頼みは消えず、ハーネスが確認待ちに入れる
        clear = files_asked_to_delete(letter.body, files)
        rest = [f for f in files if f not in asked and f not in clear]
        if not asked or not rest or not asks_delete(letter.body):
            return []
        trace.retries += 1
        self._tell("nudge", why=f"{'、'.join(rest)} も消す頼みかを確かめる")
        said = reply.text.strip() or f"{'、'.join(asked)} の削除を頼みました。"
        nudge = MORE_DELETES.format(done="、".join(asked), rest="、".join(rest))
        nudged = replace(built, messages=[*built.messages, {"role": "assistant", "content": said},
                                          {"role": "user", "content": nudge}])
        try:
            again = self._call_checked(nudged, letter, trace, task_id, None, memo_allowed, openai_tools)
        except CallerError:
            return []  # 手紙をやり直すと、受け付けた分の確認が重なる。受け付けた分だけで進める
        added: list[str] = []
        for call in again.tool_calls if again else []:
            if call.name != "delete_file" or str(call.arguments.get("path", "")) not in rest:
                continue
            res = self._run_tool(runner, call, shown, again.text)
            trace.tool_calls.append({
                "name": call.name, "arguments": call.arguments, "ok": res.ok,
                "output": res.output, "error": res.error, "pending_confirm_id": res.pending_confirm_id,
            })
            if res.pending_confirm_id:
                added.append(res.pending_confirm_id)
        return added

    def _files_to_go(self, letter: Letter, files: list[str], trace: LetterTrace, task_id: str | None,
                     only: list[str] | None = None) -> list[str]:
        """丸ごと消す頼みかもしれないファイルのうち、「頼みを済ませたらなくなる」とモデルが答えたもの。

        道具を呼ばせる伝え直しでは、``qwen3.5:4b`` は呼ばずに「しておきました」と書いて終わることがある。
        そこで、道具の書き方とは切り離して、手紙の意味だけを短く聞く。履歴やメモは渡さない。
        """
        assert self.model is not None
        out: list[str] = []
        for name in [f for f in files_maybe_to_delete(letter.body, files) if only is None or f in only][:3]:
            if name not in trace.gone_asked:
                self._tell("nudge", why=f"{name} を消す頼みかを確かめる")
                messages = gone_question(letter.body, name)
                try:
                    result = self.caller.chat(messages, "sagyo", tools=None, **self.call_options)
                except CallerError:
                    trace.gone_asked[name] = False  # 手紙をやり直すと、受け付けた分の確認が重なる。決めないまま進める
                    continue
                gone = not result.stopped_by and says_gone(result.text)
                trace.gone_asked[name] = gone
                trace.retries += 1
                self._log("sagyo", task_id, messages, result.text, [], [], 0, result, None, [], None)
            if trace.gone_asked[name]:
                out.append(name)
        return out

    def _add_missed_deletes(self, outcome: Outcome, letter: Letter, task_id: str, trace: LetterTrace) -> Outcome:
        """はっきり頼まれた削除のうち、モデルが呼ばなかった分を確認待ちに入れて、返事に書き足す。

        消すのは持ち主が承認した後だけなので、ここでは頼みを落とさないことを優先する。迷う頼み方は足さない
        （``guard.deletes``）。ページを読んだ手紙と、兄の答えを待つ手紙には足さない。
        """
        if ("delete_file" in self.hide_tools or trace.reads or not is_request(letter)
                or outcome.state not in (TaskState.DONE, TaskState.STOPPED, TaskState.WAITING_CONFIRM)):
            return outcome
        workspace = self.settings.workspace_dir
        waiting = {_same_file(workspace, str(c["arguments"].get("path", ""))) for c in trace.tool_calls
                   if c["name"] == "delete_file" and c["pending_confirm_id"]}
        files = named_workspace_files(letter.body, workspace)
        clear = [f for f in files if f in files_asked_to_delete(letter.body, files) or f in trace.said_deletes]
        missed = [f for f in clear if _same_file(workspace, f) not in waiting]
        rest = [f for f in files if f not in clear and _same_file(workspace, f) not in waiting]
        guessed = self._files_to_go(letter, files, trace, task_id, only=rest)
        text, ids = outcome.text, []
        for paths, note, why in ((missed, DELETES_ADDED, "手紙で消すよう頼まれているので、ハーネスが入れました"),
                                 (guessed, MAYBE_DELETES_ADDED, "手紙が消す頼みのようなので、ハーネスが入れました。違っていたら承認しないでください")):
            if not paths:
                continue
            added = [self._request_delete(p, why, task_id, trace) for p in paths]
            note = note.format(files="、".join(paths), ids=", ".join(added))
            self._append_notes(task_id, note)
            text, ids = f"{text}\n{note}", ids + added
        if ids:
            return Outcome(text, TaskState.WAITING_CONFIRM, waiting_for=outcome.waiting_for or ids[0])
        wrote = {_same_file(workspace, str(c["arguments"].get("path", ""))) for c in trace.tool_calls
                 if c["name"] == "write_file" and c["ok"]}
        if files and not waiting and not wrote and says_delete(text):
            return replace(outcome, text=f"{text}\n{DELETE_NOT_YET}")
        untouched = [f for f in trace.gone_asked if _same_file(workspace, f) not in waiting | wrote]
        return replace(outcome, text=f"{text}\n{FILES_UNCHANGED.format(files='、'.join(untouched))}") if untouched else outcome

    def _request_delete(self, path: str, why: str, task_id: str, trace: LetterTrace) -> str:
        """モデルの代わりに、削除を確認待ちに入れて番号を返す。"""
        arguments = {"path": path}
        self._tell("tool", name="delete_file", arguments=arguments)
        request = self.confirm.request("delete_file", arguments, task_id, why)
        res = ToolResult(ok=True, output="持ち主の確認待ちに回しました", pending_confirm_id=request.id)
        self._tell("tool_result", name="delete_file", arguments=arguments, result=res)
        trace.tool_calls.append({"name": "delete_file", "arguments": arguments, "ok": True, "output": res.output,
                                 "error": None, "pending_confirm_id": request.id, "by_harness": True})
        return request.id

    # ---------- 確認待ちの答え ----------

    def _resolve_confirms(self) -> int:
        """確認待ちのタスクに持ち主の答えが置かれていれば、実行するか取りやめて報告する。片付けた確認の数を返す。

        確認が 2 つ以上あれば番号ごとに見る。答えの来たものから片付け、全部そろったらタスクを終える。
        """
        handled = 0
        for task in self.tasks.by_state(TaskState.WAITING_CONFIRM):
            if not task.waiting_for:
                continue
            results: list[ConfirmResult] = []
            waiting: list[str] = []
            for rid in self.confirm.for_task(task.id, task.waiting_for):
                result = self.confirm.result(rid) or self._settle_confirm(rid, task.id)
                if result is None:
                    waiting.append(rid)
                    continue
                if result.outcome == STARTED:
                    # 実行の途中で見張りが止まった。もう一度は実行せず、確かめてもらう
                    result = replace(result, outcome=FAILED, text=(
                        f"{self._confirm_label(self.confirm.get(rid))}は、実行の途中で見張りが止まりました。"
                        "実行されたか分からないので、確かめてください。もう一度は実行しません。"))
                    self.confirm.save_result(result)
                results.append(result)
            fresh = [r for r in results if not r.reported]
            if not results or (waiting and not fresh):
                continue
            if fresh:
                text = "\n".join(r.text for r in fresh)
                if waiting:
                    text += f"\nまだ答えを待っているもの: {', '.join(waiting)}"
                self._append_notes(task.id, *text.splitlines())
                original = self.mailbox.find_done(task.source_letter)
                if original is not None:
                    self._send(original, text, kind="報告")
                for r in fresh:
                    self.confirm.save_result(replace(r, reported=True))
                self._say(text)
                handled += len(fresh)
            if waiting:
                self.tasks.wait_on(task.id, waiting[0])
                continue
            self.tasks.move(task.id, TaskState.WORKING)
            failed = any(r.outcome == FAILED for r in results)
            self.tasks.move(task.id, TaskState.STOPPED if failed else TaskState.DONE)
        return handled

    @staticmethod
    def _confirm_label(req: ConfirmRequest) -> str:
        """「確認番号 0001（delete_file old.md）」の形。2 つ以上のとき、どれの話か分かるようにする。"""
        path = str(req.arguments.get("path", "")).strip()
        return f"確認番号 {req.id}（{req.tool}{' ' + path if path else ''}）"

    def _settle_confirm(self, request_id: str, task_id: str) -> ConfirmResult | None:
        """答えの来た確認を 1 つ片付ける。まだ答えが無ければ None。"""
        state = self.confirm.state(request_id)
        if state is ConfirmState.PENDING:
            return None
        req = self.confirm.get(request_id)
        label = self._confirm_label(req)
        if state is ConfirmState.REJECTED:
            result = ConfirmResult(req.id, CANCELLED, f"{label}は取りやめになりました。何もしていません。")
            self.confirm.save_result(result)
            return result
        shown = self.confirm.shown(request_id)
        if (req.tool == "delete_file" and shown is not None
                and changed_since(self.settings.workspace_dir, str(req.arguments.get("path", "")), shown)):
            result = ConfirmResult(req.id, CANCELLED, f"{label}は、確認で見せたあとにファイルが変わったので、消しませんでした。")
            self.confirm.save_result(result)
            return result
        # 取り返しのつかない操作なので、取りかかる前に印を付け、途中で止まっても 2 回は実行しない
        self.confirm.save_result(ConfirmResult(req.id, STARTED))
        tool = get_tool(req.tool)
        if tool is None:
            res = ToolResult(ok=False, error=f"{req.tool} という道具はありません")
        else:
            ctx = ToolContext(settings=self.settings, memory=self.memory, task_id=task_id)
            try:
                res = tool.run(ctx, req.arguments)
            except Exception as e:
                res = ToolResult(ok=False, error=f"{e.__class__.__name__}: {e}")
        result = ConfirmResult(req.id, EXECUTED if res.ok else FAILED,
                               f"{label}が承認されたので実行しました。結果: {res.output if res.ok else res.error}")
        self.confirm.save_result(result)
        return result

    # ---------- 見回りの仕事（朝のまとめ） ----------

    def _now(self) -> datetime:
        return self.clock() if self.clock else datetime.now().astimezone()

    def _run_jobs(self) -> int:
        at = self.settings.morning_summary_at
        if not at:
            return 0
        state_path = self.settings.data_dir / "state.json"
        try:
            raw = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
        except ValueError:
            raw = {}
        last_run = {k: date.fromisoformat(v) for k, v in raw.get("last_run", {}).items()}
        now = self._now()
        done = 0
        for job in due_jobs([Job("morning_summary", parse_hhmm(at))], now, last_run):
            promises = promises_on(self.memory.text(), now.date())
            stopped = [f"{t.id} {t.title}" for t in self.tasks.by_state(TaskState.STOPPED)]
            self._send_new("muse", morning_summary_body(promises, stopped), kind="まとめ")
            last_run[job.name] = now.date()
            done += 1
        if done:
            write_atomic(state_path, json.dumps({"last_run": {k: v.isoformat() for k, v in last_run.items()}},
                                                ensure_ascii=False, indent=2))
        return done

    # ---------- 手紙を出す ----------

    def _send_receipt(self, letter: Letter) -> None:
        """依頼に受付の返事を置く。同じ手紙に受付をもう置いていれば置かない（やり直しのとき）。"""
        mode = self.settings.receipt
        if mode == "off":
            return
        if any(x.reply_to == letter.id and x.kind == "受付" for x in self.mailbox.sent_letters()):
            return
        text = RECEIPT_TEXT
        if mode == "model":
            try:
                built = self.builder.build_with_report(letter, "madoguchi")
                result = self.caller.chat(built.messages, "madoguchi", **self.call_options)
                candidate = strip_evidence(parse_reply(result.text).text)
                if (candidate and not result.stopped_by and not check_hanzi(candidate)
                        and not claims_memo(candidate, asked=False)):  # 受付ではまだ何も書いていない
                    text = candidate
            except (ContextOverflowError, CallerError):
                pass
        self._send(letter, text, kind="受付")

    def _send(self, to_letter: Letter, body: str, kind: str, memo: tuple[str, ...] = ()) -> Letter:
        reply = Letter(
            id=self.mailbox.next_id(),
            sender="dekimai",
            to=to_letter.sender,
            kind=kind,
            created_at=self._now().isoformat(timespec="seconds"),
            body=body,
            reply_to=to_letter.id,
            memo=memo,
        )
        self.mailbox.send(reply)
        return reply

    def _send_new(self, to: str, body: str, kind: str) -> Letter:
        letter = Letter(
            id=self.mailbox.next_id(),
            sender="dekimai",
            to=to,
            kind=kind,
            created_at=self._now().isoformat(timespec="seconds"),
            body=body,
        )
        self.mailbox.send(letter)
        return letter

    def _append_notes(self, task_id: str, *lines: str) -> None:
        if not lines:
            return
        path = self.tasks.notes_path(task_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = self._now().isoformat(timespec="seconds")
        with path.open("a", encoding="utf-8") as f:
            for line in lines:
                f.write(f"- {stamp} {line}\n")

    def _tell(self, event: str, **data: Any) -> None:
        """途中経過を伝える。受け取る口が無ければ何もしない。"""
        if self.on_event is not None:
            self.on_event(event, data)

    def _say(self, text: str) -> None:
        if self.echo:
            print(text, file=sys.stderr)

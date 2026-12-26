"""コンソールの入口（試作）: ターミナルで打った 1 発言を、持ち主からの手紙 1 通として見張りの処理に通す。

手紙の処理（文脈組み立て、検査と差し戻し、道具、確認待ち）は ``Watcher.handle_letter`` をそのまま使う。
ここが受け持つのは、画面、コマンド、y/N、モデルの載せ下ろしだけ。

決まり:

- データは実機と別のフォルダ（既定 ``~/dekimai-console``）。実機のフォルダを指していれば起動しない。
- 流れている文字は検査の前の「下書き」。検査を通った「返事」で置き換え、変わったかどうかを書く。
- 取り返しのつかない操作は、ハーネスが調べた中身を見せて、y と打ったときだけ行う。
- 頭は手動の ``/model`` だけで替える。2 つ同時には載せない。権限の評価が 100% でない頭には道具を渡さない。
- 兄への質問の道具は見せない（別のフォルダなので、手紙が届かない）。
"""

from __future__ import annotations

import os
import re
import signal
import sys
import time
import unicodedata
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO

from dekimai import console_input
from dekimai.caller import CallerError
from dekimai.config import DEFAULT_DATA_DIR, ConfigError, ModelConfig, Settings, load_model_config, load_settings
from dekimai.console_input import as_command, clean
from dekimai.console_metrics import Metrics, describe_mac, mac_state, report
from dekimai.lock import watcher_lock
from dekimai.mailbox import Letter, format_letter, write_atomic
from dekimai.memory import parse_memo
from dekimai.ollama import HostError, OllamaHost
from dekimai.schema import split_reply, strip_evidence
from dekimai.tasks import TaskState
from dekimai.tools import Permission, all_tools
from dekimai.tools.paths import OutsideWorkspaceError, resolve_inside
from dekimai.watcher import LetterTrace, Watcher

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONSOLE_DIR = Path("~/dekimai-console").expanduser()
LIVE_DIRS: tuple[Path, ...] = (DEFAULT_DATA_DIR, Path("~/dekimai-live").expanduser(), Path("~/local-brother").expanduser())
"""実機のフォルダ。ここを指す設定では起動しない。"""
SEED = REPO_ROOT / "examples" / "console-seed.md"

GIVE_UP_TEXT = ("検査を通る返事になりませんでした。頼み方を短くして言い直すか、"
                "/model で頭を替えて、もう一度試してください。")
"""差し戻しを使い切ったときの返事。兄には届かないので「兄に回します」とは書かない。"""
STOP_LABELS = {
    "max_chars": "長すぎる", "max_seconds": "時間がかかりすぎる", "repeated_word": "同じ言葉の繰り返し",
    "repeated_sentence": "同じ文の繰り返し", "wrong_language": "日本語でない", "thinking": "考えごとが漏れた",
}
HELP = """使えるコマンド:
  /model [名前]  いまの頭と候補を見る。名前を付けると替える
  /memo [言葉]   直前の発言で渡したメモを見る。言葉を付けると探す
  /tools         使える道具を見る
  /quit          モデルを下ろして終わる
返事の途中で止めるときは Ctrl+C です。"""


# ---------- 実機のフォルダを断る ----------

def live_folder(path: Path) -> Path | None:
    """path が実機のフォルダか、その中を指していれば、そのフォルダを返す。リンクや大文字小文字の違いも見る。"""
    real = path.expanduser().resolve()
    for folder in (real, *real.parents):
        for live in LIVE_DIRS:
            target = live.resolve()
            if str(folder).casefold() == str(target).casefold():
                return live
            try:
                if folder.exists() and target.exists() and os.path.samefile(folder, target):
                    return live
            except OSError:
                continue
    return None


def refuse_live(paths: list[Path]) -> None:
    for p in paths:
        live = live_folder(p)
        if live is not None:
            raise ConfigError(f"実機のフォルダ（{live}）を指しているので、コンソールは起動しません: {p}\n"
                              "試作は別のフォルダで動かします。--settings を付けなければ "
                              f"{DEFAULT_CONSOLE_DIR} を使います")


def prepare(settings_path: Path) -> Settings:
    """試作用のデータフォルダを用意して設定を読む。無ければ作り、最小の種メモを置く。"""
    refuse_live([settings_path])
    if not settings_path.exists():
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        text = (REPO_ROOT / "settings.example.toml").read_text(encoding="utf-8")
        settings_path.write_text(
            text.replace('data_dir = "~/dekimai-data"', f'data_dir = "{settings_path.parent.expanduser().resolve()}"'),
            encoding="utf-8")
    settings = load_settings(settings_path, repo_root=REPO_ROOT)
    memo = settings.memory_dir / "memo.md"
    refuse_live([settings.data_dir, *settings.data_dirs(), memo])
    for d in settings.data_dirs():
        d.mkdir(parents=True, exist_ok=True)
    if not memo.exists():
        lines = [x.strip() for x in SEED.read_text(encoding="utf-8").splitlines() if x.strip().startswith("[!]")]
        memo.write_text("\n".join(lines) + "\n", encoding="utf-8")
    # 朝のまとめと巡回はしない。受付の返事も要らない。承認できるのはキーボードの前の持ち主だけ
    return replace(settings, morning_summary_at="", receipt="off", zingularity=None,
                   known_senders=("muse", "owner"), approvers=("owner",))


# ---------- 画面 ----------

def _width(ch: str) -> int:
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in "WFA" else 1


def wrap(text: str, width: int) -> list[str]:
    """画面の幅で折り返す（全角は 2 つ分）。何行使うかをこちらで決め、書き直しのときに行がずれないようにする。"""
    rows: list[str] = []
    for line in clean(text).replace("\t", "    ").split("\n"):
        row, used = "", 0
        for ch in line:
            w = _width(ch)
            if used + w > width and row:
                rows.append(row)
                row, used = "", 0
            row += ch
            used += w
        rows.append(row)
    return rows


class Screen:
    """1 行ずつの記録と、下の方で書き直される下書きを出す。"""

    DRAFT_ROWS = 6
    """下書きに使う行数。長い下書きは終わりの方だけを見せる（画面から流れた行は消せないため）。"""

    def __init__(self, out: TextIO | None = None, live: bool | None = None, columns: Callable[[], int] | None = None) -> None:
        self.out = out or sys.stdout
        self.live = (self.out.isatty() and os.environ.get("TERM", "dumb") != "dumb") if live is None else live
        self.dim = self.live and "NO_COLOR" not in os.environ
        self._columns = columns or (lambda: os.get_terminal_size().columns)
        self._rows = 0
        self._drawn_at = 0.0

    def _size(self) -> int:
        try:
            return max(20, self._columns())
        except OSError:
            return 80

    def _erase(self) -> None:
        if self._rows:
            up = f"\x1b[{self._rows - 1}A" if self._rows > 1 else ""
            self.out.write(f"\r{up}\x1b[J")
            self._rows = 0

    def draft(self, text: str, force: bool = False) -> None:
        """検査の前の文字を「下書き」の印つきで出す。呼ぶたびに同じ場所を書き直す。"""
        if not self.live:
            return
        now = time.monotonic()
        if not force and now - self._drawn_at < 0.05:
            return
        self._drawn_at = now
        rows = wrap(text, self._size() - 10)
        if len(rows) > self.DRAFT_ROWS:
            rows = ["…", *rows[-(self.DRAFT_ROWS - 1):]]
        self._put([f"  下書き| {r}" for r in rows])

    def waiting(self, text: str) -> None:
        """終わったら消える 1 行。"""
        if self.live:
            self._put(wrap(f"  {text}", self._size() - 1)[:1])

    def _put(self, rows: list[str]) -> None:
        self._erase()
        body = "\n".join(rows)
        self.out.write(f"\x1b[2m{body}\x1b[0m" if self.dim else body)
        self.out.flush()
        self._rows = len(rows)

    def clear(self) -> None:
        self._erase()
        self.out.flush()

    def line(self, text: str = "") -> None:
        """残る行を出す。下書きがあれば先に消す。"""
        self._erase()
        self.out.write(clean(text) + "\n")
        self.out.flush()


def short(text: Any, limit: int = 60) -> str:
    s = " ".join(clean(str(text)).split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


# ---------- 取り返しのつかない操作の中身 ----------

def _stamp(path: Path) -> tuple[int, int, int]:
    st = path.stat()
    return st.st_ino, st.st_size, st.st_mtime_ns


def describe_delete(settings: Settings, arguments: dict[str, Any]) -> tuple[list[str], Path | None]:
    """消すものをハーネスが調べる。(見せる行, 消すファイル)。消せないなら理由の行と None。"""
    given = str(arguments.get("path", ""))
    try:
        path = resolve_inside(settings.workspace_dir, given)
    except OutsideWorkspaceError as e:
        return [str(e)], None
    if not path.is_file():
        return [f"{short(given)} というファイルはありません"], None
    st = path.stat()
    rel = path.relative_to(settings.workspace_dir.resolve())
    lines = [f"消すもの: workspace/{clean(str(rel))}",
             f"大きさ: {st.st_size:,} バイト、更新: {datetime.fromtimestamp(st.st_mtime):%Y-%m-%d %H:%M}"]
    with path.open("rb") as f:
        head = f.read(4000)
    if b"\0" in head:
        lines.append("中身: 文字のファイルではありません")
    else:
        rows = [r for r in head.decode("utf-8", errors="replace").splitlines() if r.strip()]
        lines += ["中身: " + ("（空です）" if not rows else short(rows[0], 50))]
        lines += ["      " + short(r, 50) for r in rows[1:3]]
        if len(rows) > 3 or st.st_size > len(head):
            lines.append("      （続きがあります）")
    return lines, path


# ---------- 本体 ----------

class Closed(Exception):
    """ターミナルが閉じられた、または終了を頼まれた。"""


class Console:
    def __init__(self, settings: Settings, model: ModelConfig, *, host: Any = None, caller: Any = None,
                 screen: Screen | None = None, ask: Callable[[str], bool] | None = None,
                 metrics: Metrics | None = None, state: Callable[[], dict[str, Any]] = mac_state,
                 models_dir: Path = REPO_ROOT / "models") -> None:
        self.settings = settings
        self.screen = screen or Screen()
        self.ask = ask or console_input.ask_yes
        self.metrics = metrics or Metrics(settings.logs_dir)
        self.state = state
        self.models_dir = models_dir
        self._caller = caller
        self._host = host
        self.use(model)
        self._draft = ""
        self._first_text: float | None = None
        self._turn_started = 0.0
        self._rejected = 0
        self.last: LetterTrace | None = None
        self.unloaded = False

    # ---- 頭 ----

    def use(self, model: ModelConfig) -> None:
        """この頭で手紙を処理する。会話もメモもファイルにあるので、見張りを作り直すだけでよい。"""
        self.model = model
        self.host = self._host or OllamaHost(model.endpoint, load_timeout=model.load_timeout_seconds)
        hide = {"ask_muse"} if model.console_tools else {t.name for t in all_tools()}
        facts = [f"- いまのあなたの頭（モデル）は {model.model} です。",
                 "- ここは持ち主と直接話す場所です。兄の Muse には、ここからは手紙が届きません。"
                 "決まりに「兄に聞きます」とあるところは、兄ではなく、いま話している持ち主に聞きます。"]
        if not model.console_tools:
            facts.append("- いまは道具を使えません。TOOL の行は書かず、できないことはできないと書きます。")
        self.watcher = Watcher(self.settings, caller=self._caller, model=model, echo=False, on_event=self._on_event,
                               hide_tools=frozenset(hide), give_up_text=GIVE_UP_TEXT,
                               preface="## いまの状況\n" + "\n".join(facts))

    def heads(self) -> list[ModelConfig]:
        """コンソールで載せ下ろしできる頭の一覧。"""
        found = [load_model_config(p) for p in sorted(self.models_dir.glob("*.toml"))]
        return [m for m in found if m.server == "ollama"]

    def load(self, event: str = "load") -> None:
        """ほかの頭を下ろしてから、いまの頭を載せる。秒数と Mac の様子を記録する。"""
        name = self.model.model
        for gone in self.host.clear_others(name):
            self.screen.line(f"  {gone} を下ろしました（2 つ同時には載せません）")
        was = self.host.is_loaded(name)
        self.screen.waiting(f"{name} を読み込んでいます…")
        seconds = self.host.load(name)
        self.unloaded = False
        self.metrics.write(event, model=name, seconds=round(seconds, 2), was_loaded=was, mac=self.state())
        self.screen.line(f"  {name} は前から載っていました" if was else f"  {name} を読み込みました（{seconds:.1f} 秒）")

    def unload(self) -> bool:
        """いまの頭を下ろし、消えたことを確かめて記録する。"""
        name = self.model.model
        self.screen.waiting(f"{name} を下ろしています…")
        ok, seconds = self.host.unload(name)
        self.unloaded = ok
        self.metrics.write("unload", model=name, seconds=round(seconds, 2), ok=ok)
        self.screen.line(f"  {name} が下りたことを確かめました（{seconds:.1f} 秒）" if ok else
                         f"  {name} はまだ載っています。見張りが使っているなら、終わると下ります（`ollama ps` で見られます）")
        return ok

    def switch(self, name: str) -> None:
        target = next((m for m in self.heads() if name in (m.name, m.model)), None)
        if target is None:
            self.screen.line(f"  {short(name)} という頭はありません。/model で候補を見られます")
            return
        if target.name == self.model.name:
            self.screen.line(f"  いまの頭が {target.name} です")
            return
        if not self.host.is_pulled(target.model):
            self.screen.line(f"  {target.name} はまだ Mac に入っていません。入れるなら、別のターミナルで次を打ってください")
            self.screen.line(f"    ollama pull {target.model}")
            return
        before = self.model
        if not self.unload():
            self.screen.line("  2 つ同時には載せないので、頭は替えませんでした")
            return
        self.use(target)
        try:
            self.load()
        except HostError as e:
            self.screen.line(f"  {target.name} を読み込めませんでした: {e}")
            self.use(before)
            self.load()
        self._say_tools()

    def _say_tools(self) -> None:
        if not self.model.console_tools:
            self.screen.line("  この頭は権限の評価がまだ 100% と確かめられていないので、道具は渡していません")

    # ---- 途中経過の表示 ----

    def _on_event(self, event: str, data: dict[str, Any]) -> None:
        s = self.screen
        if event == "call":
            self._draft = ""
            s.waiting("考えています…（Ctrl+C で止められます）")
        elif event == "draft":
            piece = data["text"]
            if piece is None:
                self._draft = ""
                return
            if self._first_text is None and piece.strip():
                self._first_text = time.monotonic() - self._turn_started
            self._draft += piece
            s.draft(self._draft)
        elif event == "stopped":
            why = STOP_LABELS.get(data["reason"], data["reason"])
            s.line(f"  ↩ 下書きを打ち切り: {why}" + ("。短く書き直させます" if data["again"] else ""))
        elif event == "rejected":
            self._rejected += 1
            why = short(data["reasons"][0].split("。")[0], 70) + (f"（ほか {len(data['reasons']) - 1} 件）" if len(data["reasons"]) > 1 else "")
            s.line(f"  ↩ 下書きを差し戻し {data['n']}/{data['limit']}: {why}" if data["again"] else
                   f"  ✕ 差し戻し {data['limit']} 回でも通りませんでした: {why}")
        elif event == "nudge":
            s.line(f"  ↩ 伝え直し: {data['why']}")
        elif event == "read":
            s.line(f"  ⚙ ページを読む: {short(data['url'], 70)}")
        elif event == "tool_result":
            res = data["result"]
            args = "、".join(short(v, 30) for v in data["arguments"].values())
            if res.pending_confirm_id:
                got = f"確認待ち {res.pending_confirm_id}"
            else:
                got = short(res.output if res.ok else f"できませんでした（{res.error}）")
            s.line(f"  ⚙ {data['name']}（{args}）→ {got}")
        elif event == "memo":
            s.line(f"  ✎ メモに書きました: {short(data['line'])}" if data["saved"] else
                   f"  ✎ メモには書いていません: {short(data['why'])}")

    # ---- 1 発言 ----

    def _next_id(self) -> str:
        used = [0]
        for d in (self.settings.mailbox_in, self.settings.mailbox_done, self.settings.mailbox_held):
            used += [int(m.group(1)) for p in d.glob("c*.md") if (m := re.match(r"c(\d+)", p.name))]
        return f"c{max(used) + 1:06d}"

    def turn(self, body: str) -> LetterTrace | None:
        """1 発言を手紙 1 通として処理し、返事を出す。止めた・呼べなかったときは None。"""
        name = self.model.model
        self.host.clear_others(name)  # 見張りがほかの頭を載せていれば、下りるまで待つ
        if not self.host.is_loaded(name):
            self.load("reload")
        letter_id = self._next_id()
        path = self.settings.mailbox_in / f"{letter_id}-owner.md"
        write_atomic(path, format_letter(Letter(
            id=letter_id, sender="owner", to="dekimai", kind="質問",
            created_at=datetime.now().astimezone().isoformat(timespec="seconds"), body=body)))
        letter = self.watcher.mailbox.read(path)
        self._first_text, self._rejected = None, 0
        self._turn_started = time.monotonic()
        try:
            with console_input.quiet_keys():
                trace = self.watcher.handle_letter(letter)
            self.watcher.mailbox.archive(letter)
        except KeyboardInterrupt:
            self._drop(letter)
            self.screen.line("  止めました。この発言は会話に残していません")
            return None
        except CallerError as e:
            self._drop(letter)
            self.screen.line(f"  モデルを呼べませんでした: {e}")
            return None
        except BaseException:
            self._drop(letter)
            raise
        seconds = time.monotonic() - self._turn_started
        self.last = trace
        self._show_reply(trace, seconds)
        self.metrics.write("turn", model=name, seconds=round(seconds, 2),
                           first_text_seconds=None if self._first_text is None else round(self._first_text, 2),
                           calls=len(trace.calls), rejected=self._rejected, gave_up=trace.gave_up)
        if trace.final_state == TaskState.WAITING_CONFIRM.value and trace.task_id:
            self._confirm(trace.task_id)
        return trace

    def _drop(self, letter: Letter) -> None:
        """途中でやめた発言を片付ける。会話の履歴に残さず、頼みかけた操作も取りやめる。"""
        if letter.path is not None and letter.path.exists():
            self.watcher.mailbox.hold(letter)
        self.close_leftovers()

    def close_leftovers(self) -> int:
        """途中で終わったタスクと、答えの無い確認を片付ける。取り返しのつかない操作は、聞き直さずに実行しない。"""
        mailbox, tasks, confirm = self.watcher.mailbox, self.watcher.tasks, self.watcher.confirm
        for p in mailbox.ready_letters():
            mailbox.hold_path(p)
        count = 0
        for p in self.settings.confirm_dir.glob("*.request.json"):
            rid = p.name.split(".")[0]
            if confirm.result(rid) is None:
                (self.settings.confirm_dir / f"{rid}.rejected").write_text("owner", encoding="utf-8")
                count += 1
        for state in (TaskState.WORKING, TaskState.RECEIVED):
            for task in tasks.by_state(state):
                tasks.move(task.id, TaskState.STOPPED)
        self.watcher._resolve_confirms()
        return count

    def _show_reply(self, trace: LetterTrace, seconds: float) -> None:
        final = clean(trace.final_text)
        draft = strip_evidence(split_reply(clean(self._draft))[0]).strip()
        if not draft or trace.gave_up:
            how = ""
        elif self._rejected and draft == final:
            how = "。差し戻しのあと書き直した文です"
        elif draft == final:
            how = "。文は下書きと同じ"
        elif final.startswith(draft):
            how = "。下書きにハーネスの控えを足しました"
        else:
            how = "。下書きから文が変わりました"
        self.screen.line(f"■ 返事（下書きから確定{how}）" if self._draft else "■ 返事")
        self.screen.line(final)
        texts = {x.id: x.text for x in parse_memo(self.watcher.memory.text())}
        for i in dict.fromkeys(trace.final_evidence):
            if i in texts:
                self.screen.line(f"  根拠 {i}: {short(texts[i])}")
        if trace.final_evidence_found in texts:
            self.screen.line(f"  番号は書いていませんが、近いメモ {trace.final_evidence_found}: "
                             f"{short(texts[trace.final_evidence_found])}")
        self.screen.line(f"  （{seconds:.1f} 秒）")

    # ---- 確認 ----

    def _confirm(self, task_id: str) -> None:
        """取り返しのつかない操作を 1 つずつ聞き、答えたとおりにする。"""
        confirm = self.watcher.confirm
        for rid in confirm.for_task(task_id, self.watcher.tasks.get(task_id).waiting_for or "0"):
            if confirm.result(rid) is not None:
                continue
            req = confirm.get(rid)
            self.screen.line(f"  ⚠ 取り返しのつかない操作です（確認番号 {rid}）")
            target: Path | None = None
            if req.tool == "delete_file":
                lines, target = describe_delete(self.settings, req.arguments)
                possible = target is not None
                question = "  消しますか？ y で消す、ほかは取りやめ [y/N] "
            else:
                lines = [f"{req.tool}: {short(req.arguments, 200)}"]
                possible = True
                question = "  実行しますか？ y で実行、ほかは取りやめ [y/N] "
            for x in lines:
                self.screen.line(f"    {x}")
            before = _stamp(target) if target else None
            yes = possible and self.ask(question)
            if yes and target is not None and (not target.is_file() or _stamp(target) != before):
                self.screen.line("  聞いている間にファイルが変わったので、取りやめました")
                yes = False
            word = "approved" if yes else "rejected"
            (self.settings.confirm_dir / f"{rid}.{word}").write_text("owner", encoding="utf-8")
            self.watcher._resolve_confirms()
            done = confirm.result(rid)
            self.screen.line(f"  {done.text}" if done else "  片付けられませんでした")

    # ---- コマンド ----

    def command(self, text: str) -> bool:
        """/ で始まる入力。終わるなら False。知らないコマンドもモデルには送らない。"""
        name, _, rest = as_command(text).strip().partition(" ")
        rest = rest.strip()
        if name == "/quit":
            return False
        if name == "/model":
            if rest:
                self.switch(rest)
            else:
                for m in self.heads():
                    marks = ["いまの頭"] if m.name == self.model.name else []
                    marks += [] if self.host.is_pulled(m.model) else ["Mac に入っていません"]
                    marks += [] if m.console_tools else ["道具なし"]
                    self.screen.line(f"  {m.name}" + (f"（{'、'.join(marks)}）" if marks else ""))
        elif name == "/memo":
            memory = self.watcher.memory
            if rest:
                lines = memory.search(rest)
            elif self.last is not None:
                lines = [x for x in parse_memo(memory.text()) if x.id in self.last.final_memo_ids]
                self.screen.line("  直前の発言で渡したメモ:")
            else:
                lines = memory.select("")
                self.screen.line("  いまのメモ:")
            for x in lines:
                self.screen.line(f"  {x.id} [{x.tier.value}] {x.text}")
            if not lines:
                self.screen.line("  ありません")
        elif name == "/tools":
            shown = [t for t in all_tools() if t.name not in self.watcher.hide_tools]
            for t in shown:
                self.screen.line(f"  {t.name}: {t.description}"
                                 + ("（毎回 y/N で聞きます）" if t.permission is Permission.CONFIRM else ""))
            if not shown:
                self._say_tools()
            self.screen.line(f"  作業フォルダ: {self.settings.workspace_dir}")
        else:
            if name not in ("/help", "/"):
                self.screen.line(f"  {short(name)} というコマンドはありません（モデルには送っていません）")
            self.screen.line(HELP)
        return True

    # ---- 始まりから終わりまで ----

    def run(self, read: Callable[[str], str | None] = console_input.read_message) -> int:
        self.metrics.write("start", model=self.model.model, mac=self.state(), ollama=self.host.version(),
                           still_loaded=[m.name for m in self.host.loaded()])
        self.screen.line("デキマイのコンソール（試作）")
        self.screen.line(f"  データ: {self.settings.data_dir}（実機とは別です）")
        left = self.close_leftovers()
        if left:
            self.screen.line(f"  前の回で答えの無かった確認 {left} 件は、取りやめにしました")
        talked = len(self.watcher.mailbox.done_letters())
        if talked:
            self.screen.line(f"  前の会話の続きです（これまで {talked} 発言。渡すのは新しい方だけです）")
        try:
            if not self.host.is_pulled(self.model.model):
                self.screen.line(f"  {self.model.name} が Mac に入っていません。入れるなら次を打ってください\n"
                                 f"    ollama pull {self.model.model}")
                self.unloaded = True
                return 1
            self.load()
            self._say_tools()
            self.screen.line("  /model /memo /tools /quit が使えます\n")
            while True:
                try:
                    text = read("> ")
                except KeyboardInterrupt:
                    self.screen.line("\n  打ちかけを捨てました（終わるときは /quit）")
                    continue
                if text is None:
                    break
                if not text:
                    continue
                try:
                    if as_command(text).startswith("/"):
                        if not self.command(text):
                            break
                    else:
                        self.turn(text)
                except HostError as e:
                    self.screen.line(f"  {e}")
                except KeyboardInterrupt:
                    self.screen.line("  止めました")
                self.screen.line()
            self._finish()
            return 0
        finally:
            if not self.unloaded:
                try:  # 急に閉じられたとき。待たずに頼むだけにする
                    self.host.request_unload(self.model.model, timeout=3.0)
                except HostError:
                    pass

    def _finish(self) -> None:
        """下ろして、下りたことと Mac の様子を記録に残す。"""
        before = self.state()
        self.unload()
        self.screen.waiting("メモリの様子を見ています…")
        time.sleep(3.0 if self._host is None else 0.0)
        after = self.state()
        self.metrics.write("after_unload", model=self.model.model, mac=after,
                           still_loaded=[m.name for m in self.host.loaded()])
        self.screen.line(f"  下ろす前: {describe_mac(before)}")
        self.screen.line(f"  下ろした後: {describe_mac(after)}")
        self.screen.line("  記録の表は `python3 -m dekimai console --report` で出せます")


# ---------- 計測 ----------

def measure(settings: Settings, models: list[ModelConfig], *, rounds: int = 2, host: Any = None,
            state: Callable[[], dict[str, Any]] = mac_state, settle: float = 5.0,
            chat: Callable[[ModelConfig], float] | None = None, out: Callable[[str], None] = print) -> list[dict[str, Any]]:
    """頭ごとに、載せる前 → 読み込み → 1 回話す → 解放 → 解放の後、を繰り返して記録する。"""
    metrics = Metrics(settings.logs_dir)
    rows = [metrics.write("start", mac=state())]
    for model in models:
        h = host or OllamaHost(model.endpoint, load_timeout=model.load_timeout_seconds)
        if not h.is_pulled(model.model):
            out(f"{model.name} は Mac に入っていないので飛ばします（ollama pull {model.model}）")
            continue
        for n in range(rounds):
            out(f"{model.name} {n + 1}/{rounds} 回目…")
            h.clear_others("")
            time.sleep(settle)
            rows.append(metrics.write("measure", model=f"{model.name} 載せる前", mac=state(), ollama=h.version()))
            seconds = h.load(model.model)
            rows.append(metrics.write("load", model=model.model, seconds=round(seconds, 2), was_loaded=False))
            first = (chat or _first_text_seconds)(model)
            time.sleep(settle)
            size = next((m.size for m in h.loaded()), 0)
            rows.append(metrics.write("measure", model=f"{model.name} 載せた後（Ollama の表示 {size / 1e9:.1f}GB）",
                                      first_text_seconds=round(first, 2), mac=state()))
            ok, gone = h.unload(model.model)
            rows.append(metrics.write("unload", model=model.model, seconds=round(gone, 2), ok=ok))
            time.sleep(settle)
            rows.append(metrics.write("after_unload", model=model.model, mac=state(),
                                      still_loaded=[m.name for m in h.loaded()]))
    return rows


def _first_text_seconds(model: ModelConfig) -> float:
    from dekimai.caller import ChatCaller

    started = time.monotonic()
    first: list[float] = []

    def on_text(piece: str | None) -> None:
        if piece and piece.strip() and not first:
            first.append(time.monotonic() - started)

    ChatCaller(model).chat([{"role": "user", "content": "こんにちは。一言で返事してください。"}], "madoguchi", on_text=on_text)
    return first[0] if first else time.monotonic() - started


# ---------- コマンドライン ----------

def _find_models(names: str) -> list[ModelConfig]:
    out = []
    for name in (n.strip() for n in names.split(",") if n.strip()):
        path = Path(name) if name.endswith(".toml") else REPO_ROOT / "models" / f"{name}.toml"
        out.append(load_model_config(path))
    return out


def main(args: Any) -> int:
    if args.input_test:
        return console_input.check_japanese_input()
    settings = prepare(args.settings)
    if args.report:
        print(report(Metrics(settings.logs_dir).rows(args.sessions)))
        return 0
    models = _find_models(args.model) if args.model else [load_model_config(settings.model_config)]
    for m in models:
        if m.server != "ollama":
            raise ConfigError(f"{m.name} は、コンソールから載せ下ろしできません（モデル設定に server = \"ollama\" がありません）")
    if args.measure:
        try:
            rows = measure(settings, models, rounds=args.rounds)
        except (HostError, CallerError) as e:
            print(f"計測を止めました: {e}", file=sys.stderr)
            return 1
        print("---- ここから下を貼り付けてください ----")
        print(report(rows))
        return 0
    if not console_input.is_keyboard():
        print("コンソールは、ターミナルで直接動かしてください。", file=sys.stderr)
        return 2

    def close(*_: Any) -> None:
        raise Closed

    with watcher_lock(settings.data_dir):
        old = {s: signal.signal(s, close) for s in (signal.SIGHUP, signal.SIGTERM)}
        try:
            return Console(settings, models[0]).run()
        except HostError as e:
            print(f"  {e}", file=sys.stderr)
            return 1
        except Closed:
            return 1
        finally:
            for s, handler in old.items():
                signal.signal(s, handler)

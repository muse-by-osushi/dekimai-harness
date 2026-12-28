"""動いているデキマイとターミナルで話す（``dekimai console --live``）。

打った 1 発言を持ち主からの手紙として ``mailbox/in/`` に置き、``mailbox/out/`` に返事が届くのを待って画面に出す。
考える、道具を使う、メモに書く、ファイルを消すのは、いつもの見張りだけ。だから兄 Muse と手紙をやり取りしている
同じデキマイが、同じメモで答える。

決まり:

- 見張り（``Watcher``）は作らない。見張りの鍵も取らない。書くのは、自分の手紙、確認への答え、どこまで見せたかの印だけ。
- 兄の手紙や、ほかの手紙で頼まれた確認には触らない。件数を知らせるだけにする。
- 取り返しのつかない操作は、ハーネスが調べた中身を見せて、y と打ったときだけ承認を置く。見せたときのファイルの印も渡し、
  見張りが消す直前に比べる。
- 頭は見るだけ。替えると、兄に返事をする頭まで替わるため。
- 見張りが止まっていれば、手紙は置かない。
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from dekimai import console_input
from dekimai.config import ConfigError, ModelConfig, Settings, load_model_config, load_settings
from dekimai.console import REPO_ROOT, Closed, Screen, closing_signals, describe_delete, live_folder, short
from dekimai.console_input import as_command
from dekimai.lock import watcher_lock, watcher_running
from dekimai.mailbox import Letter, LetterFormatError, Mailbox, format_letter, write_atomic
from dekimai.memory import MemoryStore
from dekimai.ollama import HostError, OllamaHost
from dekimai.tasks import Task, TaskState, TaskTable
from dekimai.tools import Permission, all_tools
from dekimai.tools.confirm import STARTED, ConfirmQueue, ConfirmState
from dekimai.tools.delete_file import file_stamp

ID_RE = re.compile(r"\d{8}-\d{6}-console")
"""コンソールから置いた手紙の番号。日時で始めるので、兄の手紙と置いた順に並ぶ。"""
SHOWN_NAME = "console_shown.json"
"""どの返事まで見せたかの印。次に開いたときに、見ていない返事だけを出すため。"""
LOCK_NAME = "console.lock"
LOOK_SECONDS = 0.2
HOST_CHECK_SECONDS = 10.0
NO_REPLY_SECONDS = 5.0

HELP = """使えるコマンド:
  /model         いまの頭を見る（ここでは替えられません）
  /memo [言葉]   メモを見る。言葉を付けると探す
  /tools         使える道具を見る
  /quit          モデルを下ろして終わる
返事を待つのをやめるときは Ctrl+C です。返事は、届いたら次に出します。"""


class LiveConsole:
    def __init__(self, settings: Settings, model: ModelConfig, *, host: Any = None, screen: Screen | None = None,
                 ask: Callable[[str], bool] | None = None, sleep: Callable[[float], None] = time.sleep) -> None:
        self.settings = settings
        self.model = model
        self.screen = screen or Screen()
        self.ask = ask or console_input.ask_yes
        self.sleep = sleep
        self.host = host
        if host is None and model.server == "ollama":
            self.host = OllamaHost(model.endpoint, load_timeout=model.load_timeout_seconds)
        self.mailbox = Mailbox(in_dir=settings.mailbox_in, out_dir=settings.mailbox_out, done_dir=settings.mailbox_done,
                               held_dir=settings.mailbox_held, known_senders=settings.known_senders)
        self.tasks = TaskTable(settings.tasks_dir)
        self.confirm = ConfirmQueue(settings.confirm_dir, settings.approvers)
        self.memory = MemoryStore(settings.memory_dir, settings.name_dictionary)
        self.said: dict[str, str] = {}
        """この回に置いた手紙の番号と本文。"""
        self.answered: set[str] = set()
        self.current: str | None = None
        """いま返事を待っている手紙の番号。待つのをやめたら None。"""
        self._last = ""
        """直前の発言。"""
        self._before: set[str] = set()
        """いまの発言を置いたときに、もう in/ にあった手紙。"""
        self._started = 0.0
        self._host_checked = 0.0
        self._host_down = False
        self.shown = self._load_shown()

    # ---- 届いた返事 ----

    def _numbers(self) -> list[tuple[int, Path]]:
        found = [(int(m.group(1)), p) for p in self.settings.mailbox_out.glob("d*.md") if (m := re.match(r"d(\d+)-", p.name))]
        return sorted(found)

    def _load_shown(self) -> int:
        """どこまで見せたか。初めて開いたときは、いまある分を全部見せたことにする。"""
        newest = max((n for n, _ in self._numbers()), default=0)
        path = self.settings.data_dir / SHOWN_NAME
        try:
            return min(int(json.loads(path.read_text(encoding="utf-8"))["shown"]), newest)
        except (OSError, ValueError, KeyError, TypeError):
            self._save_shown(newest)
            return newest

    def _save_shown(self, number: int) -> None:
        write_atomic(self.settings.data_dir / SHOWN_NAME, json.dumps({"shown": number}))

    def show_new(self) -> int:
        """コンソールの発言への返事と報告で、まだ見せていないものを届いた順に出す。出した数を返す。"""
        count = 0
        for number, path in self._numbers():
            if number <= self.shown:
                continue
            try:
                letter = self.mailbox.read(path)
            except (LetterFormatError, OSError, UnicodeDecodeError):
                letter = None
            if letter is not None and letter.to == "owner" and ID_RE.fullmatch(letter.reply_to or ""):
                self._show(letter)
                count += 1
            self.shown = number
            self._save_shown(number)
        return count

    def _show(self, letter: Letter) -> None:
        asked = letter.reply_to or ""
        now = asked == self.current
        if letter.kind == "報告":
            self.screen.line("■ 報告")
        elif now and asked not in self.answered:
            self.screen.line("■ 返事")
        else:
            self.screen.line(f"■ 前の発言「{short(self._words(asked), 30)}」への返事")
        self.screen.line(letter.body)
        for line in letter.memo:
            self.screen.line(f"  ✎ メモに書きました: {short(line)}")
        if letter.kind != "報告" and letter.kind != "受付":
            if now and asked not in self.answered:
                self.screen.line(f"  （{time.monotonic() - self._started:.1f} 秒）")
            self.answered.add(asked)

    def _words(self, letter_id: str) -> str:
        if letter_id in self.said:
            return self.said[letter_id]
        for folder in (self.settings.mailbox_done, self.settings.mailbox_held, self.settings.mailbox_in):
            path = folder / f"{letter_id}-owner.md"
            try:
                return self.mailbox.read(path).body
            except (LetterFormatError, OSError, UnicodeDecodeError):
                continue
        return letter_id

    # ---- 待つ ----

    def _ahead(self, letter_id: str | None) -> bool:
        """自分より先に片付ける手紙があるか。置いたときにもうあった手紙は、番号が後でも処理の途中かもしれない。"""
        mine = f"{letter_id}-owner.md" if letter_id else None
        return any(mine is None or p.name < mine or p.name in self._before for p in self.mailbox.ready_letters())

    def _tries(self, letter_id: str | None) -> int:
        try:
            failed = json.loads((self.settings.data_dir / "failed_letters.json").read_text(encoding="utf-8"))
            return int(failed[f"{letter_id}-owner.md"]["tries"])
        except (OSError, ValueError, KeyError, TypeError):
            return 0

    def _status(self, letter_id: str | None, waited: float) -> str:
        if not watcher_running(self.settings.data_dir):
            return "デキマイが止まっています。動き出すと返事が届きます"
        if letter_id in self.answered:
            return "手紙を片付けています…"
        if self._ahead(letter_id):
            return "先に届いた手紙に返事を書いています。そのあとに続けます"
        if tries := self._tries(letter_id):
            return f"エラーが出たので、30 秒ほどおいてやり直しています（{tries} 回目）"
        if self.host is not None and waited - self._host_checked >= HOST_CHECK_SECONDS:
            self._host_checked = waited
            try:
                self.host.version()
                self._host_down = False
            except HostError:
                self._host_down = True
        if self._host_down:
            return "Ollama につながりません。動き出すと返事が届きます"
        return "考えています…"

    def _wait(self, done: Callable[[], bool], letter_id: str | None) -> bool:
        """``done`` になるまで、届いた返事を出しながら待つ。Ctrl+C でやめたら False。"""
        started = time.monotonic()
        self._host_checked, self._host_down = 0.0, False
        try:
            with console_input.quiet_keys():
                while True:
                    ready = done()  # 先に見る。返事は片付けの前に置かれるので、終わっていれば返事ももう届いている
                    self.show_new()
                    if ready:
                        self.screen.clear()
                        return True
                    waited = time.monotonic() - started
                    self.screen.waiting(f"{self._status(letter_id, waited)} {waited:.0f} 秒（Ctrl+C で待つのをやめます）")
                    self.sleep(LOOK_SECONDS)
        except KeyboardInterrupt:
            self.screen.line("  待つのをやめました。返事は、届いたら次に出します（Enter だけ押すと見に行きます）")
            return False

    # ---- 1 発言 ----

    def _new_id(self) -> str:
        at = datetime.now()
        folders = (self.settings.mailbox_in, self.settings.mailbox_done, self.settings.mailbox_held)
        while True:
            letter_id = f"{at:%Y%m%d-%H%M%S}-console"
            if not any((d / f"{letter_id}-owner.md").exists() for d in folders):
                return letter_id
            at += timedelta(seconds=1)

    def turn(self, body: str) -> None:
        """1 発言を手紙として置き、返事と、頼んだ操作の確認まで済ませる。"""
        if not watcher_running(self.settings.data_dir):
            self.screen.line("  デキマイが止まっているので、送りませんでした")
            return
        self._one_head()
        letter_id = self._new_id()
        path = self.settings.mailbox_in / f"{letter_id}-owner.md"
        self.said[letter_id] = self._last = body
        self._before = {p.name for p in self.mailbox.ready_letters()}
        self.current, self._started = letter_id, time.monotonic()
        write_atomic(path, format_letter(Letter(
            id=letter_id, sender="owner", to="dekimai", kind="質問",
            created_at=datetime.now().astimezone().isoformat(timespec="seconds"), body=body)))
        gone_at: list[float] = []

        def done() -> bool:
            # 返事は、タスクの状態を書いて手紙を片付ける前に届く。確認を聞き漏らさないように、片付くまで待つ
            if path.exists():
                gone_at.clear()
                return False
            if letter_id in self.answered:
                return True
            gone_at.append(time.monotonic())
            return time.monotonic() - gone_at[0] >= NO_REPLY_SECONDS

        finished = self._wait(done, letter_id)
        self.current = None
        if finished and letter_id not in self.answered:
            self.screen.line("  手紙は片付きましたが、返事がありませんでした")
        if finished:
            self.ask_confirms()

    # ---- 確認 ----

    def _open_confirms(self, task: Task) -> list[str]:
        return [rid for rid in self.confirm.for_task(task.id, task.waiting_for or "0")
                if self.confirm.result(rid) is None and self.confirm.state(rid) is ConfirmState.PENDING]

    def _waiting_tasks(self) -> tuple[list[tuple[Task, list[str]]], int]:
        """(コンソールで頼んだ、答えの無い確認, ほかの手紙で頼まれた確認の件数)。"""
        mine, others = [], 0
        for task in self.tasks.by_state(TaskState.WAITING_CONFIRM):
            rids = self._open_confirms(task)
            if not rids:
                continue
            if ID_RE.fullmatch(task.source_letter):
                mine.append((task, rids))
            else:
                others += len(rids)
        return mine, others

    def ask_confirms(self) -> None:
        """コンソールで頼んだ取り返しのつかない操作を 1 つずつ聞き、答えを置いて、済むまで待つ。"""
        for _, rids in self._waiting_tasks()[0]:
            answers = [(rid, *self._ask_one(rid)) for rid in rids]  # 全部聞いてから置く。報告が 1 通で済むように
            for rid, yes, shown in answers:
                self.confirm.answer(rid, yes, "owner", shown)
            self._wait(lambda: all(self._settled(rid) for rid in rids), None)

    def _settled(self, request_id: str) -> bool:
        result = self.confirm.result(request_id)
        return result is not None and result.outcome != STARTED and result.reported

    def _ask_one(self, request_id: str) -> tuple[bool, list[int] | None]:
        """1 つの操作の中身を見せて聞く。(承認か, 見せたファイルの印)。"""
        req = self.confirm.get(request_id)
        self.screen.line(f"  ⚠ 取り返しのつかない操作です（確認番号 {request_id}）")
        if req.tool != "delete_file":
            self.screen.line(f"    {req.tool}: {short(req.arguments, 200)}")
            return self.ask("  実行しますか？ y で実行、ほかは取りやめ [y/N] "), None
        lines, target = describe_delete(self.settings, req.arguments)
        shown = file_stamp(target) if target is not None else None
        for x in lines:
            self.screen.line(f"    {x}")
        if shown is None:
            return False, None
        return self.ask("  消しますか？ y で消す、ほかは取りやめ [y/N] "), shown

    # ---- 頭 ----

    def _one_head(self) -> None:
        """練習用のコンソールなどが別の頭を載せていれば下ろす。2 つ同時に載せないため。"""
        if self.host is None:
            return
        try:
            for gone in self.host.clear_others(self.model.model):
                self.screen.line(f"  {gone} を下ろしました（2 つ同時には載せません）")
        except HostError as e:
            self.screen.line(f"  {e}")

    def load(self) -> None:
        """話し始めを待たせないように、先に載せておく。載らなくても、手紙が届けば見張りが載せる。"""
        if self.host is None:
            return
        self._one_head()
        name = self.model.model
        try:
            was = self.host.is_loaded(name)
            self.screen.waiting(f"{name} を読み込んでいます…")
            seconds = self.host.load(name)
            self.screen.line(f"  {name} は前から載っていました" if was else f"  {name} を読み込みました（{seconds:.1f} 秒）")
        except HostError as e:
            self.screen.line(f"  {e}")

    def _busy(self) -> bool:
        return bool(self.mailbox.ready_letters() or self.tasks.by_state(TaskState.WORKING))

    def unload(self) -> None:
        """待っている手紙が無ければ下ろす。"""
        if self.host is None:
            return
        name = self.model.model
        if self._busy() and watcher_running(self.settings.data_dir):
            self.screen.line(f"  手紙の返事を書いている途中なので、{name} は下ろしませんでした")
            return
        try:
            self.screen.waiting(f"{name} を下ろしています…")
            ok, seconds = self.host.unload(name)
            self.screen.line(f"  {name} が下りたことを確かめました（{seconds:.1f} 秒）" if ok else f"  {name} はまだ載っています")
        except HostError as e:
            self.screen.line(f"  {e}")

    # ---- コマンド ----

    def command(self, text: str) -> bool:
        """/ で始まる入力。終わるなら False。知らないコマンドも手紙にはしない。"""
        name, _, rest = as_command(text).strip().partition(" ")
        rest = rest.strip()
        if name == "/quit":
            return False
        if name == "/model":
            self.screen.line(f"  いまの頭: {self.model.name}（{self.model.model}）")
            if rest:
                self.screen.line("  ここでは替えられません。Muse に返事をする頭まで替わるためです。替えて試すときは練習用で話してください")
        elif name == "/memo":
            if rest:
                lines = self.memory.search(rest)
            else:
                lines = self.memory.select(self._last)
                self.screen.line("  直前の発言に近いメモ:" if self._last else "  いまのメモ（一部）:")
            for x in lines:
                self.screen.line(f"  {x.id} [{x.tier.value}] {x.text}")
            if not lines:
                self.screen.line("  ありません")
        elif name == "/tools":
            for t in all_tools():
                self.screen.line(f"  {t.name}: {t.description}"
                                 + ("（毎回 y/N で聞きます）" if t.permission is Permission.CONFIRM else ""))
            self.screen.line(f"  作業フォルダ: {self.settings.workspace_dir}")
        else:
            if name not in ("/help", "/"):
                self.screen.line(f"  {short(name)} というコマンドはありません（デキマイには送っていません）")
            self.screen.line(HELP)
        return True

    # ---- 始まりから終わりまで ----

    def _safely(self, act: Callable[[], Any]) -> Any:
        """画面の側の思わぬエラーで閉じないようにする。手紙と返事はファイルに残っている。"""
        try:
            return act()
        except KeyboardInterrupt:
            self.screen.line("  止めました")
        except Closed:
            raise
        except Exception as e:
            self.screen.line(f"  エラーが起きました（{e.__class__.__name__}: {e}）")
        return None

    def run(self, read: Callable[[str], str | None] = console_input.read_message) -> int:
        live = live_folder(self.settings.data_dir) is not None
        self.screen.line("デキマイのコンソール（Muse と手紙をやり取りしているデキマイにつながっています）" if live else
                         "デキマイのコンソール（手紙でつなぐ形の試し）")
        self.screen.line(f"  データ: {self.settings.data_dir}")
        self.show_new()
        if not watcher_running(self.settings.data_dir):
            self.screen.line("  デキマイが止まっているので、話せません。見張りを動かしてから、もう一度開いてください")
            return 1
        others = self._waiting_tasks()[1]
        if others:
            self.screen.line(f"  ほかの手紙で頼まれた確認が {others} 件、答えを待っています（ここでは聞きません）")
        self.load()
        self.screen.line("  /model /memo /tools /quit が使えます\n")
        try:
            while True:
                self._safely(self.show_new)
                self._safely(self.ask_confirms)
                try:
                    text = read("> ")
                except KeyboardInterrupt:
                    self.screen.line("\n  打ちかけを捨てました（終わるときは /quit）")
                    continue
                if text is None:
                    break
                if not text:
                    continue
                if as_command(text).startswith("/"):
                    if self._safely(lambda: self.command(text)) is False:
                        break
                else:
                    self._safely(lambda: self.turn(text))
                self.screen.line()
            self.unload()
            return 0
        except Closed:  # 急に閉じられたとき。待たずに頼むだけにする
            if self.host is not None and not self._busy():
                try:
                    self.host.request_unload(self.model.model, timeout=3.0)
                except HostError:
                    pass
            return 1


def main(settings_path: Path) -> int:
    settings = load_settings(settings_path, repo_root=REPO_ROOT)
    missing = [d for d in (settings.mailbox_in, settings.mailbox_out, settings.memory_dir) if not d.is_dir()]
    if missing:
        raise ConfigError(f"デキマイのデータフォルダがありません: {missing[0]}")
    if "owner" not in settings.known_senders or "owner" not in settings.approvers:
        raise ConfigError("設定の known_senders と approvers に owner が入っていないので、コンソールからは話せません")
    if not console_input.is_keyboard():
        print("コンソールは、ターミナルで直接動かしてください。")
        return 2
    with watcher_lock(settings.data_dir, LOCK_NAME, "コンソール"), closing_signals():
        return LiveConsole(settings, load_model_config(settings.model_config)).run()

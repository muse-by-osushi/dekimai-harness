"""コンソールの入力: 日本語の変換や貼り付けで、書きかけを送らないための部品。

このファイルは標準ライブラリだけで動き、ほかの部品を使わない。1 つだけ取り出して、日本語入力を試せる::

    python3 dekimai/console_input.py

考え方:

- 1 行の入力は Python の ``input()``（readline）に任せる。変換中の文字はターミナルが持っていて、
  確定するまでこちらに届かないので、変換を決める Enter では送られない。
  （キーを 1 つずつ受け取る作りにすると、ここが崩れやすい）
- 何行かを貼り付けると、1 行目の改行で送られてしまう。続きがすぐ届いていたら 1 通にまとめ、送る前に聞く。
- 返事を待つ間に打った文字は画面に出さず、次に聞く前に捨てる。確認の y が、先に打った文字で決まらないようにする。
- 承認は、ターミナルのキーボードから ``y`` と打ったときだけ。ほかのプログラムが流し込んだ y は受け付けない。
"""

from __future__ import annotations

import contextlib
import difflib
import os
import re
import select
import sys
import unicodedata
from collections.abc import Iterator

try:
    import termios
    import tty
except ImportError:  # Windows では使えない
    termios = None  # type: ignore[assignment]
    tty = None  # type: ignore[assignment]

try:
    import readline
except ImportError:
    readline = None  # type: ignore[assignment]

PASTE_WAIT_SECONDS = 0.08
"""Enter のあと、貼り付けの続きが届くのを待つ秒数。手で打つ次の文字より十分短い。"""


def clean(text: str) -> str:
    """画面を崩す文字（エスケープ、制御文字、向きを変える文字）を除く。改行とタブは残す。"""
    return "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch) not in ("Cc", "Cf", "Co", "Cs"))


def is_keyboard() -> bool:
    """入力と画面の両方がターミナルか。"""
    return termios is not None and sys.stdin.isatty() and sys.stdout.isatty()


def flush_input() -> None:
    """先に打ってあった文字を捨てる。"""
    if termios is not None and sys.stdin.isatty():
        termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)


@contextlib.contextmanager
def quiet_keys() -> Iterator[None]:
    """返事を待つ間、打った文字を画面に出さない（下書きの表示が崩れないように）。Ctrl+C は効く。"""
    if termios is None or not sys.stdin.isatty():
        yield
        return
    fd = sys.stdin.fileno()
    before = termios.tcgetattr(fd)
    now = termios.tcgetattr(fd)
    now[3] &= ~termios.ECHO
    termios.tcsetattr(fd, termios.TCSANOW, now)
    try:
        yield
    finally:
        termios.tcsetattr(fd, termios.TCSANOW, before)


def _rest_of_paste() -> str:
    """Enter の直後にもう届いている文字（貼り付けの続き）を読む。無ければ空。"""
    if termios is None or not sys.stdin.isatty():
        return ""
    fd = sys.stdin.fileno()
    before = termios.tcgetattr(fd)
    got = b""
    try:
        tty.setcbreak(fd, termios.TCSANOW)  # 最後の行に改行が無くても読めるようにする
        now = termios.tcgetattr(fd)
        now[3] &= ~termios.ECHO
        termios.tcsetattr(fd, termios.TCSANOW, now)
        while select.select([fd], [], [], PASTE_WAIT_SECONDS)[0]:
            chunk = os.read(fd, 4096)
            if not chunk:
                break
            got += chunk
    finally:
        termios.tcsetattr(fd, termios.TCSANOW, before)
    return got.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")


def read_message(prompt: str = "> ") -> str | None:
    """1 通分の文を読む。送るものが無ければ空、入力が終われば（Ctrl+D）None。

    何行かの貼り付けは 1 通にまとめ、送る前に聞く。
    """
    flush_input()
    try:
        first = input(prompt)
    except EOFError:
        return None
    text = first
    rest = _rest_of_paste()
    if rest:
        text = first + "\n" + rest
    text = clean(text.replace("\r", "\n")).strip()
    lines = text.count("\n") + 1
    if lines > 1:
        if rest:
            for line in clean(rest).strip("\n").splitlines():
                print(f"  {line}")
        if not ask_yes(f"{lines} 行を 1 通にまとめて送りますか？ [y/N] "):
            print("  送りませんでした。")
            return ""
    return text


def ask_yes(question: str) -> bool:
    """``y`` と打ったときだけ True。先に打った文字は捨ててから聞く。ほかの答えと Ctrl+C はすべて「いいえ」。"""
    if not is_keyboard():
        print(f"{question}（キーボードからの入力ではないので、いいえとみなします）")
        return False
    flush_input()
    try:
        answer = input(question)
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    if _rest_of_paste():  # 貼り付けた文字の中の y で決まらないようにする
        return False
    return answer.strip() == "y"


def as_command(text: str) -> str:
    """「／ｍｏｄｅｌ」のような全角の書き方も、コマンドとして読めるようにそろえる。コマンドでなければそのまま。"""
    if text[:1] in ("/", "／"):
        return unicodedata.normalize("NFKC", text)
    return text


# ---------- 日本語入力の確かめ ----------

CHECKS: tuple[tuple[str, str, str], ...] = (
    ("漢字の変換", "今日は図書館に行きました",
     "ひらがなで打って変換し、Enter で確定してから、もう一度 Enter で送ってください。"),
    ("変換のやめ直し", "やり直しました",
     "先に何か打って、変換の途中で Esc か Backspace で全部消します。それから右の文を打って送ってください。"),
    ("文字を消す", "東京",
     "「東京都」と打って確定し、Backspace を 1 回だけ押して「東京」にしてから送ってください。"),
    ("途中に入れる", "日曜の朝10時",
     "「日曜の10時」と打って確定し、左矢印で戻って「朝」を入れてから送ってください（数字は半角でも全角でもよい）。"),
    ("3 行の貼り付け", "牛乳\n卵\nパン",
     "下の 3 行をコピーして貼り付けてください。「まとめて送りますか」と出たら y です。"),
)


def compare_sent(got: str, want: str) -> str:
    """届いた文を、same（同じ）/ notation（表記だけ違う）/ cut（途中で切れた）/ other（別の文）に分ける。

    「行きました」と「いきました」のように、違うところが漢字とかなだけなら最後まで届いているので、誤送信とは数えない。
    """
    def norm(s: str) -> str:
        return "\n".join(x.strip() for x in unicodedata.normalize("NFKC", s).strip().splitlines())

    g, w = norm(got), norm(want)
    if g == w:
        return "same"
    if g and w.startswith(g):
        return "cut"
    changed = [op for op in difflib.SequenceMatcher(None, g, w, autojunk=False).get_opcodes() if op[0] != "equal"]

    def kana_for_kanji(op: tuple[str, int, int, int, int]) -> bool:
        a, b = g[op[1]:op[2]], w[op[3]:op[4]]
        return any(re.fullmatch(r"[ぁ-んァ-ヶー]+", x) and re.search(r"[一-龠々]", y) for x, y in ((a, b), (b, a)))

    if all(kana_for_kanji(op) for op in changed):
        return "notation"
    for n in range(1, len(w)):  # かなで打ちかけて切れた文は、見本を頭から切ったものと比べる
        head = difflib.SequenceMatcher(None, g, w[:n], autojunk=False).get_opcodes()
        if g and all(op[0] == "equal" or kana_for_kanji(op) for op in head) and g[-1] == w[n - 1]:
            return "cut"
    return "other"


SENT_LABELS = {"cut": "途中で切れた文", "other": "別の文"}


def check_japanese_input() -> int:
    """日本語入力を順に試し、書きかけが送られなかったかを表にする。モデルもデータフォルダも使わない。"""
    if not is_keyboard():
        print("ターミナルで直接動かしてください。", file=sys.stderr)
        return 2
    print("日本語入力の確かめ（全部で 5 つ、モデルは使いません）")
    print("飛ばすときは /skip、やめるときは /quit と打ちます。\n")
    rows: list[str] = []
    quit_now = False
    for i, (name, want, how) in enumerate(CHECKS, start=1):
        print(f"[{i}/{len(CHECKS)}] {name}\n  {how}")
        print("  送る文:\n" + "\n".join(f"{x}" for x in want.splitlines()))
        wrong: list[str] = []
        while True:
            try:
                got = read_message("> ")
            except KeyboardInterrupt:
                print("\n  （打ちかけを捨てました。もう一度どうぞ）")
                continue
            command = as_command(got or "").strip()
            if got is None or command == "/quit":
                quit_now = True
                break
            if command == "/skip":
                rows.append(f"－ {name}: 飛ばした")
                break
            if got == "":
                continue
            kind = compare_sent(got, want)
            if kind in ("same", "notation"):
                rows.append(f"{'OK' if not wrong else 'NG'} {name}: 先に届いた文 {len(wrong)} 件"
                            + (f" {wrong}" if wrong else "")
                            + (f"（表記だけ違う: {got[:30]}）" if kind == "notation" else ""))
                if kind == "notation":
                    print("  表記は違いますが、文は最後まで届いています。変換を決める Enter で届いたのなら、それは誤送信です。")
                print("  届きました。\n" if not wrong else "  届きました（その前に、送る文と違う文が届いています）。\n")
                break
            wrong.append(f"{SENT_LABELS[kind]}「{got[:30]}」")
            print(f"  届いた文: 「{got}」（{SENT_LABELS[kind]}）")
            print("  変換を決める Enter で送られたのなら、それが誤送信です。もう一度どうぞ。")
            if len(wrong) >= 3:
                rows.append(f"NG {name}: 3 回とも違う文が届いた {wrong}")
                print()
                break
        if quit_now:
            break
    backend = "なし" if readline is None else getattr(readline, "backend", None) or (
        "editline" if "libedit" in (readline.__doc__ or "") else "readline")
    print("---- ここから下を貼り付けてください ----")
    print("\n".join(rows) or "（何も試していません）")
    print(f"Python {sys.version.split()[0]} / 行の編集 {backend} / {os.environ.get('TERM_PROGRAM', '?')} / "
          f"{os.environ.get('LANG', 'LANG なし')}")
    return 0 if rows and all(r.startswith("OK") for r in rows) and not quit_now else 1


if __name__ == "__main__":
    raise SystemExit(check_japanese_input())

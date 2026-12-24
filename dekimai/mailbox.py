"""郵便受け: 兄 Muse と持ち主からの手紙を 1 通 1 ファイルで受け取り、返事を置く。

手紙の形::

    ---
    id: 0012
    from: muse
    to: dekimai
    reply_to: 0011
    kind: 依頼
    created_at: 2026-12-21T09:00:00+09:00
    ---
    日曜のテニスの予定をメモに入れておいて。

決まり:

- 書きかけを読まないように、差出人は一時ファイル（先頭が ``.`` か末尾が ``.tmp``）に
  書いてから名前を変えて置く。見張りはそれ以外のファイルだけを読む。
- 頭の ``from`` を正とする。本文の署名と違えば返事に注記する。
- 知らない差出人の手紙は処理せず保留にする。
- 読み終えた手紙は done/ に移す。上書きで消さない。

信頼の前提: 手紙のフォルダに書けるのは、家の中（同じ Mac の上）の兄 Muse と持ち主だけ、
という前提で、頭の ``from`` をそのまま信じる。フォルダに書ける人なら誰でも ``from`` を
偽れるので、これは本人確認ではない。署名の検査（``signature_mismatch``）は取り違えに
気づくための注記で、なりすましは防げない。家の外から手紙が届く形にするなら、
兄と持ち主だけが知る鍵で手紙に印（HMAC など）を付けて確かめる仕組みが要る（将来の課題）。
"""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

LETTER_SUFFIX = ".md"


class LetterFormatError(ValueError):
    """手紙の頭の書き方が決まりどおりでないときに投げる。"""


@dataclass
class Letter:
    """1 通の手紙。"""

    id: str
    sender: str
    """差出人（頭の ``from``）。"""
    to: str
    kind: str
    created_at: str
    body: str
    reply_to: str | None = None
    path: Path | None = None
    """読み込んだファイルの場所（書く前の手紙なら None）。"""


_HEADER_RE = re.compile(r"\A---\n(.*?)\n---\n?(.*)\Z", re.S)
_REQUIRED = ("id", "from", "to", "kind", "created_at")


def parse_letter(text: str, path: Path | None = None) -> Letter:
    """手紙の文字列を読む。頭が決まりどおりでなければ LetterFormatError。"""
    m = _HEADER_RE.match(text.replace("\r\n", "\n"))
    if not m:
        raise LetterFormatError("手紙の頭（--- で囲んだ部分）がありません")
    header: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if not line.strip():
            continue
        if ":" not in line:
            raise LetterFormatError(f"頭の行が「名前: 値」の形ではありません: {line!r}")
        key, value = line.split(":", 1)
        header[key.strip()] = value.strip()
    missing = [k for k in _REQUIRED if not header.get(k)]
    if missing:
        raise LetterFormatError(f"頭に {', '.join(missing)} がありません")
    return Letter(
        id=header["id"],
        sender=header["from"],
        to=header["to"],
        kind=header["kind"],
        created_at=header["created_at"],
        reply_to=header.get("reply_to") or None,
        body=m.group(2).strip("\n"),
        path=path,
    )


def format_letter(letter: Letter) -> str:
    """手紙をファイルに書く文字列にする。"""
    lines = [
        "---",
        f"id: {letter.id}",
        f"from: {letter.sender}",
        f"to: {letter.to}",
    ]
    if letter.reply_to:
        lines.append(f"reply_to: {letter.reply_to}")
    lines += [
        f"kind: {letter.kind}",
        f"created_at: {letter.created_at}",
        "---",
        letter.body,
        "",
    ]
    return "\n".join(lines)


def is_ready_file(path: Path) -> bool:
    """書きかけでない手紙ファイルか（一時ファイルは読まない）。"""
    name = path.name
    return (
        path.is_file()
        and not name.startswith(".")
        and not name.endswith(".tmp")
        and name.endswith(LETTER_SUFFIX)
    )


def write_atomic(path: Path, text: str) -> None:
    """一時ファイルに書いてから名前を変える。読む側が書きかけを見ないため。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def signature_mismatch(letter: Letter, known_names: dict[str, tuple[str, ...]]) -> str | None:
    """本文の最後の署名が差出人と食い違っていれば、注記の文を返す。

    ``known_names`` は差出人ごとの呼び名（例: ``{"muse": ("Muse", "兄")}``）。
    署名らしい行が無ければ何も言わない。

    TODO: 署名の見つけ方は実際の手紙を見て調整する。
    """
    lines = [ln.strip() for ln in letter.body.splitlines() if ln.strip()]
    if not lines:
        return None
    last = lines[-1].lstrip("—-― ").strip()
    if len(last) > 20:
        return None  # 署名にしては長いので本文とみなす
    for sender, names in known_names.items():
        if any(last == n or last.endswith(n) for n in names):
            if sender != letter.sender:
                return f"差出人は {letter.sender} ですが、本文の署名は「{last}」になっています。"
            return None
    return None


class Mailbox:
    """郵便受けのフォルダを扱う。"""

    def __init__(
        self,
        in_dir: Path,
        out_dir: Path,
        done_dir: Path,
        held_dir: Path,
        known_senders: tuple[str, ...],
    ) -> None:
        self.in_dir = in_dir
        self.out_dir = out_dir
        self.done_dir = done_dir
        self.held_dir = held_dir
        self.known_senders = known_senders

    def ready_letters(self) -> list[Path]:
        """届いていて、読める状態の手紙を古い順（名前順）に返す。"""
        if not self.in_dir.exists():
            return []
        return sorted(p for p in self.in_dir.iterdir() if is_ready_file(p))

    def read(self, path: Path) -> Letter:
        """手紙を読む。"""
        return parse_letter(path.read_text(encoding="utf-8"), path=path)

    def is_known_sender(self, letter: Letter) -> bool:
        """処理してよい差出人か。"""
        return letter.sender in self.known_senders

    def archive(self, letter: Letter) -> Path:
        """読み終えた手紙を done/ に移す。"""
        return self._move(letter, self.done_dir)

    def hold(self, letter: Letter) -> Path:
        """処理しない手紙（知らない差出人など）を held/ に移す。"""
        return self._move(letter, self.held_dir)

    def _move(self, letter: Letter, dest_dir: Path) -> Path:
        if letter.path is None:
            raise ValueError("ファイルから読んだ手紙ではありません")
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / letter.path.name
        if dest.exists():  # 上書きで消さない
            dest = dest_dir / f"{letter.path.stem}-{datetime.now():%Y%m%d%H%M%S}{LETTER_SUFFIX}"
        shutil.move(str(letter.path), dest)
        letter.path = dest
        return dest

    def next_id(self) -> str:
        """デキマイが振る次の番号（``d0001`` の形）。

        兄が振る番号（``0012`` など数字だけ）と重ならないよう、デキマイの番号は ``d`` で始める。
        out/ にある返事の番号を見て、まだ使っていない番号を返す。
        """
        used = [0]
        if self.out_dir.exists():
            for p in self.out_dir.glob(f"*{LETTER_SUFFIX}"):
                m = re.match(r"d(\d+)", p.stem)
                if m:
                    used.append(int(m.group(1)))
        return f"d{max(used) + 1:04d}"

    def hold_path(self, path: Path) -> Path:
        """頭が読めない手紙を、読まずに held/ へ移す。"""
        self.held_dir.mkdir(parents=True, exist_ok=True)
        dest = self.held_dir / path.name
        if dest.exists():
            dest = self.held_dir / f"{path.stem}-{datetime.now():%Y%m%d%H%M%S}{LETTER_SUFFIX}"
        shutil.move(str(path), dest)
        return dest

    def _letters_in(self, directory: Path) -> list[Letter]:
        letters: list[Letter] = []
        if not directory.exists():
            return letters
        for p in sorted(directory.iterdir()):
            if not is_ready_file(p):
                continue
            try:
                letters.append(self.read(p))
            except (LetterFormatError, OSError, UnicodeDecodeError):
                continue
        return letters

    def done_letters(self) -> list[Letter]:
        """読み終えた手紙（done/）。会話の履歴に使う。"""
        return self._letters_in(self.done_dir)

    def sent_letters(self) -> list[Letter]:
        """デキマイが置いた返事（out/）。"""
        return self._letters_in(self.out_dir)

    @property
    def cited_dir(self) -> Path:
        """根拠の番号を消す前の返事の控え（``out/.cited/<番号>.md``）。兄の読む手紙ではない。"""
        return self.out_dir / ".cited"

    def replies_with_evidence(self) -> list[Letter]:
        """デキマイが置いた返事を、根拠の番号が付いたままの文で返す（会話の履歴に使う）。

        番号の無い返事ばかりが履歴に並ぶと、モデルがそれをまねて根拠を書かなくなる恐れがあるため。
        控えが無い返事（番号の無かったもの、前の版が送ったもの）は、送った文のまま。
        """
        letters = self.sent_letters()
        for letter in letters:
            path = self.cited_dir / f"{letter.id}.md"
            try:
                letter.body = path.read_text(encoding="utf-8").strip("\n")
            except (OSError, UnicodeDecodeError):
                continue
        return letters

    def find_done(self, letter_id: str) -> Letter | None:
        """読み終えた手紙を番号で探す。"""
        return next((x for x in self.done_letters() if x.id == letter_id), None)

    def send(self, letter: Letter, cited: str | None = None) -> Path:
        """返事を out/ に置く（一時ファイルを経由する）。

        ``cited`` は根拠の番号を消す前の文。送る文と違えば控えを残す。
        """
        copy = self.cited_dir / f"{letter.id}.md"
        if cited is not None and cited != letter.body:
            write_atomic(copy, cited + "\n")
        else:
            copy.unlink(missing_ok=True)  # out/ を片付けて同じ番号がまた使われたとき、前の返事の控えを残さない
        path = self.out_dir / f"{letter.id}-{letter.sender}-to-{letter.to}{LETTER_SUFFIX}"
        write_atomic(path, format_letter(letter))
        letter.path = path
        return path

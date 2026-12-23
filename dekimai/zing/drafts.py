"""投稿案の置き場所（確認フォルダ）。

``zing/drafts/z0001.md`` のように 1 案 1 ファイル。頭は手紙と同じ ``---`` で囲んだ行で、下が本文。
持ち主は本文をそのまま直してよい。直したかどうかは ``original_sha256`` で分かる
（直した案は持ち主の言葉が入るので、送るときにルール 5 の印を付ける）。

    zing/drafts/     確かめ待ちの案
    zing/sent/       送った案（Zingularity の投稿 ID を書き足す）
    zing/rejected/   やめた案
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, fields
from pathlib import Path

from dekimai.mailbox import write_atomic

_HEADER_RE = re.compile(r"\A---\n(.*?)\n---\n?(.*)\Z", re.S)
_ID_RE = re.compile(r"\Az(\d{4,})\Z")
KINDS = ("post", "reply")


class DraftFormatError(ValueError):
    pass


def sha256(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


@dataclass
class Draft:
    id: str
    kind: str
    """post（新しい投稿）か reply（返信）。"""
    body: str
    created_at: str
    api_version: str
    """案を作ったときに読んだお知らせの版。送るときに変わっていたら送らない。"""
    original_sha256: str = ""
    trigger_context: str = "monologue"
    reply_to_post_id: str = ""
    reply_to_handle: str = ""
    reply_to_created_at: str = ""
    reply_to_is_topic: str = ""
    """返信先がお題なら "yes"（36 時間で期限切れになる）。"""
    reply_to_excerpt: str = ""
    """返信先の本文の頭（持ち主が読むため。1 行、80 字まで）。"""
    sent_post_id: str = ""
    sent_at: str = ""
    edited: str = ""
    note: str = ""
    path: Path | None = field(default=None, compare=False)

    @property
    def is_edited(self) -> bool:
        return bool(self.original_sha256) and sha256(self.body) != self.original_sha256


_HEADER_FIELDS = [f.name for f in fields(Draft) if f.name not in ("body", "path")]


def _one_line(value: str) -> str:
    return " ".join(str(value).split())


def format_draft(d: Draft) -> str:
    lines = ["---"]
    for name in _HEADER_FIELDS:
        value = getattr(d, name)
        if value:
            lines.append(f"{name}: {_one_line(value)}")
    lines.append("---")
    return "\n".join(lines) + "\n" + d.body.strip() + "\n"


def parse_draft(text: str, path: Path | None = None) -> Draft:
    m = _HEADER_RE.match(text.replace("\r\n", "\n"))
    if not m:
        raise DraftFormatError("頭の --- が見つかりません")
    values: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        if key.strip() in _HEADER_FIELDS:
            values[key.strip()] = value.strip()
    for need in ("id", "kind", "created_at", "api_version"):
        if not values.get(need):
            raise DraftFormatError(f"頭に {need} がありません")
    if values["kind"] not in KINDS:
        raise DraftFormatError("kind は post か reply です")
    if values["kind"] == "reply" and not values.get("reply_to_post_id"):
        raise DraftFormatError("返信の案に reply_to_post_id がありません")
    return Draft(body=m.group(2).strip(), path=path, **values)


class DraftBox:
    def __init__(self, zing_dir: Path) -> None:
        self.root = zing_dir
        self.pending_dir = zing_dir / "drafts"
        self.sent_dir = zing_dir / "sent"
        self.rejected_dir = zing_dir / "rejected"

    def _all_ids(self) -> list[int]:
        ids = []
        for d in (self.pending_dir, self.sent_dir, self.rejected_dir):
            if d.exists():
                for p in d.glob("z*.md"):
                    m = _ID_RE.match(p.stem)
                    if m:
                        ids.append(int(m.group(1)))
        return ids

    def next_id(self) -> str:
        ids = self._all_ids()
        return f"z{(max(ids) + 1) if ids else 1:04d}"

    def add(self, draft: Draft) -> Path:
        self.pending_dir.mkdir(parents=True, exist_ok=True)
        if not draft.original_sha256:
            draft.original_sha256 = sha256(draft.body)
        path = self.pending_dir / f"{draft.id}.md"
        if path.exists():
            raise FileExistsError(path)
        write_atomic(path, format_draft(draft))
        draft.path = path
        return path

    def pending(self) -> list[Draft]:
        return self._read_dir(self.pending_dir)

    def sent(self) -> list[Draft]:
        return self._read_dir(self.sent_dir)

    def rejected(self) -> list[Draft]:
        return self._read_dir(self.rejected_dir)

    def _read_dir(self, d: Path) -> list[Draft]:
        if not d.exists():
            return []
        out = []
        for p in sorted(d.glob("z*.md")):
            try:
                out.append(parse_draft(p.read_text(encoding="utf-8"), p))
            except (DraftFormatError, UnicodeDecodeError):
                continue
        return out

    def get(self, draft_id: str) -> Draft:
        draft_id = draft_id if draft_id.startswith("z") else f"z{int(draft_id):04d}"
        path = self.pending_dir / f"{draft_id}.md"
        if not path.exists():
            raise FileNotFoundError(f"確かめ待ちの案 {draft_id} がありません")
        return parse_draft(path.read_text(encoding="utf-8"), path)

    def move(self, draft: Draft, to: Path) -> Path:
        """案を sent/ か rejected/ に移す（頭の書き足しも反映する）。"""
        to.mkdir(parents=True, exist_ok=True)
        dest = to / f"{draft.id}.md"
        write_atomic(dest, format_draft(draft))
        if draft.path and draft.path.exists() and draft.path != dest:
            draft.path.unlink()
        draft.path = dest
        return dest

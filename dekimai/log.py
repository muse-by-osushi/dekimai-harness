"""記録: モデル呼び出し 1 回を 1 行として、1 日 1 ファイルに残す。

logs/2026-12-21.jsonl のように置く。改善はいつもこの記録と評価セットで比べる。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any


@dataclass
class CallRecord:
    mode: str
    task_id: str | None
    messages: list[dict[str, Any]]
    """渡した文脈の全文（ページの本文だけは除く）。"""
    raw_output: str
    """生の出力。"""
    model: str = ""
    repairs_applied: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    """検査で見つかった問題（検査の名前）。"""
    retries: int = 0
    stopped_by: str | None = None
    """打ち切った理由（guard.stop.StopReason の値）。"""
    elapsed_seconds: float = 0.0
    usage: dict[str, Any] = field(default_factory=dict)
    """API が返すトークン数など（項目名は実装時に確認）。"""
    evidence: list[str] = field(default_factory=list)
    """モデルが返事に書いた根拠の番号。"""
    evidence_found: str | None = None
    """ハーネスが見つけた、答えのもとになったメモの行の番号（``guard.support``）。モデルの番号とは混ぜない。"""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    """道具の呼び出しと結果、確認待ちにした操作と承認した人。"""
    one_sentence: dict[str, Any] | None = None
    """「一文で」と頼んだ手紙だけ。短い行を渡したか（``short_self``）と、返事の文の数（``sentences``）。"""
    read_url: str | None = None
    """この回に読んだページの URL（本文は残さない）。"""
    at: str = field(default_factory=lambda: datetime.now().astimezone().isoformat(timespec="seconds"))


def redact_page_bodies(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """ページの本文（name が page のメッセージ）を、文字数だけの印に置き換える。

    ページの本文は記録にも会話の履歴にも残さない決まり（読む手の決まり）。
    """
    out = []
    for m in messages:
        if m.get("name") == "page":
            out.append({**m, "content": f"[ページ本文 {len(str(m.get('content', '')))} 字（記録しない）]"})
        else:
            out.append(m)
    return out


class CallLog:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def write(self, record: CallRecord) -> Path:
        """1 行追記する。ページの本文は残さない。"""
        record.messages = redact_page_bodies(record.messages)
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / f"{record.at[:10]}.jsonl"
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(record), ensure_ascii=False) + "\n")
        return path

    def read_day(self, day: str) -> list[dict[str, Any]]:
        path = self.directory / f"{day}.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

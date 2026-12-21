"""確認待ちの列。

取り返しのつかない操作は confirm/ に内容を書き出し、持ち主が承認ファイルを
置くまで実行しない。モデルの賢さに頼らず、仕組みだけで止める。

置き方::

    confirm/0003.request.json   ハーネスが書く（何をしたいか）
    confirm/0003.approved       持ち主が置く（中身は承認した人の名前）
    confirm/0003.rejected       持ち主が置く（やめる）
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any

from dekimai.mailbox import write_atomic


class ConfirmState(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


@dataclass
class ConfirmRequest:
    id: str
    tool: str
    arguments: dict[str, Any]
    task_id: str | None
    reason: str
    """デキマイがなぜそうしたいか（モデルの言葉）。"""
    created_at: str


class ConfirmQueue:
    """confirm/ フォルダを扱う。"""

    def __init__(self, directory: Path, approvers: tuple[str, ...]) -> None:
        self.directory = directory
        self.approvers = approvers

    def request(self, tool: str, arguments: dict[str, Any], task_id: str | None, reason: str) -> ConfirmRequest:
        """確認待ちに積む。"""
        self.directory.mkdir(parents=True, exist_ok=True)
        existing = [int(p.name.split(".")[0]) for p in self.directory.glob("*.request.json")]
        req = ConfirmRequest(
            id=f"{(max(existing) + 1) if existing else 1:04d}",
            tool=tool,
            arguments=arguments,
            task_id=task_id,
            reason=reason,
            created_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        )
        write_atomic(
            self.directory / f"{req.id}.request.json",
            json.dumps(asdict(req), ensure_ascii=False, indent=2),
        )
        return req

    def state(self, request_id: str) -> ConfirmState:
        """承認されたか。承認ファイルの中身が承認できる人の名前でなければ承認とみなさない。"""
        approved = self.directory / f"{request_id}.approved"
        rejected = self.directory / f"{request_id}.rejected"
        if rejected.exists():
            return ConfirmState.REJECTED
        if approved.exists():
            who = approved.read_text(encoding="utf-8").strip()
            if who in self.approvers:
                return ConfirmState.APPROVED
        return ConfirmState.PENDING

    def get(self, request_id: str) -> ConfirmRequest:
        """確認待ちの中身を読む。"""
        raw = json.loads((self.directory / f"{request_id}.request.json").read_text(encoding="utf-8"))
        return ConfirmRequest(**raw)

    def pending(self) -> list[str]:
        """まだ答えの無い確認待ちの番号。"""
        if not self.directory.exists():
            return []
        ids = sorted(p.name.split(".")[0] for p in self.directory.glob("*.request.json"))
        return [i for i in ids if self.state(i) is ConfirmState.PENDING]

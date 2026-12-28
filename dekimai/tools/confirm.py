"""確認待ちの列。

取り返しのつかない操作は confirm/ に内容を書き出し、持ち主が承認ファイルを
置くまで実行しない。モデルの賢さに頼らず、仕組みだけで止める。

置き方::

    confirm/0003.request.json   ハーネスが書く（何をしたいか）
    confirm/0003.approved       持ち主が置く（中身は承認した人の名前）
    confirm/0003.rejected       持ち主が置く（やめる）
    confirm/0003.shown.json     コンソールが承認の前に書く（持ち主に見せたときのファイルの印。消す直前に比べる。無くてもよい）
    confirm/0003.result.json    ハーネスが書く（答えを受けて何をしたか。同じ操作を 2 回しないための印）

1 つの返事で 2 つ以上の操作を頼んだときは、番号ごとに答えを待ち、答えの来たものから実行する。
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


STARTED = "started"
"""実行に取りかかった。この印のまま残っていたら、実行の途中で見張りが止まっている。"""
EXECUTED = "executed"
FAILED = "failed"
CANCELLED = "cancelled"


@dataclass
class ConfirmResult:
    """答えを受けて何をしたか。"""

    id: str
    outcome: str
    """STARTED / EXECUTED / FAILED / CANCELLED のどれか。"""
    text: str = ""
    """持ち主と兄に伝える文。"""
    reported: bool = False
    """報告の手紙を出したか。"""


class ConfirmQueue:
    """confirm/ フォルダを扱う。"""

    def __init__(self, directory: Path, approvers: tuple[str, ...]) -> None:
        self.directory = directory
        self.approvers = approvers
        self.leftover: list[ConfirmRequest] = []
        """途中で終わった処理が積んだ確認。手紙をやり直す間だけ入れておき、同じ操作なら新しい番号を作らずに使う。"""

    def request(self, tool: str, arguments: dict[str, Any], task_id: str | None, reason: str) -> ConfirmRequest:
        """確認待ちに積む。やり直しで同じ操作がもう積んであれば（``leftover``）、それを返す。"""
        for old in self.leftover:
            if (old.tool, old.arguments, old.task_id) == (tool, arguments, task_id):
                self.leftover.remove(old)
                return old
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

    def answer(self, request_id: str, approve: bool, who: str, shown: list[int] | None = None) -> None:
        """持ち主の答えを置く。``shown`` は見せたファイルの印で、承認より先に書く。"""
        if approve and shown is not None:
            write_atomic(self.directory / f"{request_id}.shown.json", json.dumps(shown))
        write_atomic(self.directory / f"{request_id}.{'approved' if approve else 'rejected'}", who)

    def shown(self, request_id: str) -> list[int] | None:
        """承認のときに見せたファイルの印。書かれていなければ None、読めなければ空（どのファイルとも合わない）。"""
        path = self.directory / f"{request_id}.shown.json"
        if not path.exists():
            return None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return raw if isinstance(raw, list) else []

    def get(self, request_id: str) -> ConfirmRequest:
        """確認待ちの中身を読む。"""
        raw = json.loads((self.directory / f"{request_id}.request.json").read_text(encoding="utf-8"))
        return ConfirmRequest(**raw)

    def for_task(self, task_id: str, first: str) -> list[str]:
        """そのタスクが待っている確認の番号（番号順）。

        ``first`` はタスクの ``waiting_for``。それより前の番号は、もう片付けた印（``result.json``）のあるものだけを入れる。
        タスクの番号が使い回されても、前の仕事の古い確認待ちを拾って実行しないため。
        """
        if not self.directory.exists():
            return []
        ids = sorted((p.name.split(".")[0] for p in self.directory.glob("*.request.json")), key=int)
        return [i for i in ids if (int(i) >= int(first) or self.result(i)) and self.get(i).task_id == task_id]

    def unfinished(self, task_id: str, since: str) -> list[ConfirmRequest]:
        """そのタスクが積んで、まだ何もしていない確認（番号順）。

        ``since`` はタスクを作った日時。それより前のものは、同じ番号を使った前の仕事の残りなので入れない。
        """
        if not self.directory.exists():
            return []
        start = datetime.fromisoformat(since)
        ids = sorted((p.name.split(".")[0] for p in self.directory.glob("*.request.json")), key=int)
        requests = [self.get(i) for i in ids if self.result(i) is None]
        return [r for r in requests if r.task_id == task_id and datetime.fromisoformat(r.created_at) >= start]

    def withdraw(self, request: ConfirmRequest, why: str) -> None:
        """もう要らない確認を取り下げる。後から承認されても実行しない。"""
        self.save_result(ConfirmResult(request.id, CANCELLED, why, reported=True))

    def result(self, request_id: str) -> ConfirmResult | None:
        """答えを受けて何をしたか。まだ何もしていなければ None。"""
        path = self.directory / f"{request_id}.result.json"
        if not path.exists():
            return None
        return ConfirmResult(**json.loads(path.read_text(encoding="utf-8")))

    def save_result(self, result: ConfirmResult) -> None:
        write_atomic(self.directory / f"{result.id}.result.json",
                     json.dumps(asdict(result), ensure_ascii=False, indent=2))

    def pending(self) -> list[str]:
        """まだ答えの無い確認待ちの番号。"""
        if not self.directory.exists():
            return []
        ids = sorted(p.name.split(".")[0] for p in self.directory.glob("*.request.json"))
        return [i for i in ids if self.state(i) is ConfirmState.PENDING and self.result(i) is None]

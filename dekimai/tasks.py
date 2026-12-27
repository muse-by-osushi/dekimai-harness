"""タスク表: 仕事ごとの状態と作業メモ。

置き場所（データフォルダの tasks/ の下）::

    tasks/0007/task.json   状態など
    tasks/0007/notes.md    作業メモ（再起動後の引き継ぎ用）
    tasks/0007/unfinished_memo.json   処理の途中で memo.md に書いた行（やり直すときに外す。終われば消える）
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path

from dekimai.mailbox import write_atomic


class TaskState(str, Enum):
    RECEIVED = "受付"
    WORKING = "作業中"
    WAITING_MUSE = "兄待ち"
    WAITING_CONFIRM = "確認待ち"
    DONE = "完了"
    STOPPED = "止まった"


# 進んでよい状態の組み合わせ
ALLOWED_TRANSITIONS: dict[TaskState, set[TaskState]] = {
    TaskState.RECEIVED: {TaskState.WORKING, TaskState.DONE, TaskState.STOPPED},
    TaskState.WORKING: {TaskState.WAITING_MUSE, TaskState.WAITING_CONFIRM, TaskState.DONE, TaskState.STOPPED},
    TaskState.WAITING_MUSE: {TaskState.WORKING, TaskState.STOPPED},
    TaskState.WAITING_CONFIRM: {TaskState.WORKING, TaskState.STOPPED},
    TaskState.DONE: set(),
    TaskState.STOPPED: {TaskState.WORKING},
}


@dataclass
class Task:
    id: str
    title: str
    state: TaskState
    source_letter: str
    """このタスクのもとになった手紙の番号。"""
    created_at: str
    updated_at: str
    waiting_for: str | None = None
    """兄待ちなら質問の手紙番号、確認待ちなら確認の番号（2 つ以上なら、まだ答えの無い最初の番号）、モデルを呼べずに止まったなら「モデル」、
    処理の途中で落ちたなら「やり直し」。兄の答えを処理している間は、作業中でも質問の手紙番号を残す（途中で落ちても続きが分かるように）。"""
    history: list[str] = field(default_factory=list)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class TaskTable:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def create(self, title: str, source_letter: str) -> Task:
        self.directory.mkdir(parents=True, exist_ok=True)
        ids = [int(p.name) for p in self.directory.iterdir() if p.is_dir() and p.name.isdigit()]
        task = Task(
            id=f"{(max(ids) + 1) if ids else 1:04d}",
            title=title,
            state=TaskState.RECEIVED,
            source_letter=source_letter,
            created_at=_now(),
            updated_at=_now(),
        )
        self._save(task)
        return task

    def get(self, task_id: str) -> Task:
        raw = json.loads((self.directory / task_id / "task.json").read_text(encoding="utf-8"))
        raw["state"] = TaskState(raw["state"])
        return Task(**raw)

    def move(self, task_id: str, new_state: TaskState, waiting_for: str | None = None) -> Task:
        """状態を進める。決まりに無い進み方は ValueError。"""
        task = self.get(task_id)
        if new_state not in ALLOWED_TRANSITIONS[task.state]:
            raise ValueError(f"{task.state.value} から {new_state.value} には進めません")
        task.history.append(f"{_now()} {task.state.value} → {new_state.value}")
        task.state = new_state
        task.waiting_for = waiting_for
        task.updated_at = _now()
        self._save(task)
        return task

    def wait_on(self, task_id: str, waiting_for: str) -> Task:
        """状態は変えずに、待っている相手（まだ答えの無い確認の番号など）だけを書き換える。"""
        task = self.get(task_id)
        if task.waiting_for != waiting_for:
            task.waiting_for = waiting_for
            task.updated_at = _now()
            self._save(task)
        return task

    def restore(self, task: Task) -> None:
        """タスクを、前に読んだときの中身に戻す（処理できずに終わった回を無かったことにする）。"""
        self._save(task)

    def by_state(self, state: TaskState) -> list[Task]:
        if not self.directory.exists():
            return []
        tasks = [self.get(p.name) for p in sorted(self.directory.iterdir()) if (p / "task.json").exists()]
        return [t for t in tasks if t.state is state]

    def notes_path(self, task_id: str) -> Path:
        return self.directory / task_id / "notes.md"

    # ---- 処理の途中で書いたメモの控え（task.json に項目を足すと、前の版に戻したときに読めなくなる） ----

    def _unfinished_path(self, task_id: str) -> Path:
        return self.directory / task_id / "unfinished_memo.json"

    def unfinished_memo(self, task_id: str) -> list[str]:
        """終わっていない処理で、メモに書いた行。"""
        path = self._unfinished_path(task_id)
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []

    def note_memo(self, task_id: str, line: str) -> None:
        """メモに書いた行を控える。処理が終わったら ``clear_unfinished`` で消す。"""
        write_atomic(self._unfinished_path(task_id), json.dumps([*self.unfinished_memo(task_id), line], ensure_ascii=False))

    def clear_unfinished(self, task_id: str) -> None:
        self._unfinished_path(task_id).unlink(missing_ok=True)

    def _save(self, task: Task) -> None:
        data = asdict(task)
        data["state"] = task.state.value
        write_atomic(self.directory / task.id / "task.json", json.dumps(data, ensure_ascii=False, indent=2))

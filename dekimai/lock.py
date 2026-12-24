"""同じデータフォルダの見張りを 2 つ動かさないための鍵。

2 つ動くと、同じ手紙を両方が読んで返事を 2 回作り、先に片付けられた方が止まる。
データフォルダの ``watcher.lock`` に ``flock`` をかける。プロセスが終わると（落ちたときも）OS が外すので、
ファイルが残っていても次に動かすときの邪魔にならない。
"""

from __future__ import annotations

import fcntl
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

LOCK_NAME = "watcher.lock"


class AlreadyRunningError(RuntimeError):
    """同じデータフォルダの見張りが、もう動いているときに投げる。"""


@contextmanager
def watcher_lock(data_dir: Path) -> Iterator[None]:
    """見張りが動いている間だけ鍵をかける。もう動いていれば待たずに AlreadyRunningError。"""
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / LOCK_NAME
    with path.open("a+", encoding="utf-8") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            f.seek(0)
            pid = f.read().strip()
            who = f"（プロセス番号 {pid}）" if pid else ""
            raise AlreadyRunningError(
                f"このデータフォルダの見張りは、もう動いています{who}。2 つは動かせません: {data_dir}"
            ) from None
        f.truncate(0)
        f.write(str(os.getpid()))
        f.flush()
        yield

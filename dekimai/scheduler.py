"""見回り: 朝のまとめなど、決まった時刻の仕事を見張りの列に積む。

macOS の launchd で見張りを起こす（launchd/ にひな形）。Mac が眠っている間は動かない。

朝のまとめ: 毎朝 1 回、今日の約束と止まったタスクを兄に手紙で送る。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time


@dataclass(frozen=True)
class Job:
    name: str
    at: time
    """毎日この時刻を過ぎたら 1 回だけ動かす。"""


def parse_hhmm(value: str) -> time:
    """``"07:30"`` を time にする。"""
    hour, minute = value.split(":")
    return time(int(hour), int(minute))


def due_jobs(jobs: list[Job], now: datetime, last_run: dict[str, date]) -> list[Job]:
    """今動かすべき仕事を返す。

    その日の時刻を過ぎていて、今日まだ動かしていないものだけ。
    Mac が眠っていて時刻を過ぎた場合も、起きたあと最初の見回りで 1 回動く。
    """
    today = now.date()
    return [j for j in jobs if now.time() >= j.at and last_run.get(j.name) != today]


def morning_summary_body(promises_today: list[str], stopped_tasks: list[str]) -> str:
    """朝のまとめの手紙の本文。モデルを使わず、決まった形で書く。"""
    lines = ["おはようございます。今日のまとめです。", "", "■ 今日の約束"]
    lines += [f"- {p}" for p in promises_today] or ["- ありません"]
    lines += ["", "■ 止まっているタスク"]
    lines += [f"- {t}" for t in stopped_tasks] or ["- ありません"]
    return "\n".join(lines)

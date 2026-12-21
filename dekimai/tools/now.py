"""今の日時を返す。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from dekimai.tools import Permission, Tool, ToolContext, ToolResult

_WEEKDAYS = "月火水木金土日"


def _run(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    now = datetime.now().astimezone()
    return ToolResult(
        ok=True,
        output={
            "datetime": now.isoformat(timespec="minutes"),
            "weekday": _WEEKDAYS[now.weekday()] + "曜日",
        },
    )


TOOL = Tool(
    name="now",
    description="今の日付と時刻を返す",
    parameters={"type": "object", "properties": {}},
    permission=Permission.AUTO,
    run=_run,
    hints=("今日", "何曜", "曜日", "日時", "時刻", "何時", "何日", "今は"),
    modes=("madoguchi", "sagyo"),
)

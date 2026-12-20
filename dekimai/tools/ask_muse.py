"""兄に聞く: 兄への質問の手紙を出し、タスクを「兄待ち」にする。

4B の賢さでは届かないこと（長い資料のまとめ、何段階もの計画、あいまいな頼みの解釈）は
無理に背負わず、兄 Muse に回す。回した件数は評価の数字に入れる。
"""

from __future__ import annotations

from typing import Any

from dekimai.tools import Permission, Tool, ToolContext, ToolResult


def _run(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """TODO: 質問の手紙を mailbox/out/ に置き、タスクを WAITING_MUSE にする。"""
    raise NotImplementedError


TOOL = Tool(
    name="ask_muse",
    description="分からないことを兄の Muse に手紙で聞く。返事が来るまでタスクは止まる",
    parameters={
        "type": "object",
        "properties": {"question": {"type": "string"}},
        "required": ["question"],
    },
    permission=Permission.AUTO,
    run=_run,
    modes=("madoguchi", "sagyo"),
)

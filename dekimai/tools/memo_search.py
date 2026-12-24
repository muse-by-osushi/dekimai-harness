"""メモを引く: 記憶フォルダを言葉で検索する。"""

from __future__ import annotations

from typing import Any

from dekimai.tools import Permission, Tool, ToolContext, ToolResult


def _run(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    if ctx.memory is None:
        return ToolResult(ok=False, error="記憶が読み込まれていません")
    items = ctx.memory.search(str(args.get("query", "")), limit=10)
    return ToolResult(ok=True, output=[f"[{i.id}] {i.text}" for i in items])


TOOL = Tool(
    name="memo_search",
    description="メモを言葉で探す。結果の番号は根拠（evidence）に書ける",
    parameters={
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
    },
    permission=Permission.AUTO,
    run=_run,
    hints=("メモ", "いつ", "覚え", "約束", "予定"),
    modes=("madoguchi", "sagyo"),
)

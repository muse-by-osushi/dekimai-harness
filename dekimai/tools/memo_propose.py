"""メモを提案する: 記憶への書き込みを提案する（保存は検査の後）。"""

from __future__ import annotations

from typing import Any

from dekimai.schema import MemoProposal
from dekimai.tools import Permission, Tool, ToolContext, ToolResult


def _run(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    if ctx.memory is None:
        return ToolResult(ok=False, error="記憶が読み込まれていません")
    proposal = MemoProposal(
        kind=str(args.get("kind", "")),
        content=str(args.get("content", "")),
        when=args.get("when"),
        who=args.get("who"),
    )
    result = ctx.memory.propose(proposal, read_happened=ctx.read_happened)
    return ToolResult(ok=result.saved, output=result.message, error=None if result.saved else result.message,
                      memo_line=result.line)


TOOL = Tool(
    name="memo_propose",
    description="メモに書きたいことを提案する。約束には日時（when）が必要",
    parameters={
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": ["person", "promise", "fact", "lesson"]},
            "content": {"type": "string"},
            "when": {"type": ["string", "null"]},
            "who": {"type": ["string", "null"]},
        },
        "required": ["kind", "content"],
    },
    permission=Permission.AUTO,
    run=_run,
)

"""作業フォルダの中のファイルを読む。"""

from __future__ import annotations

from typing import Any

from dekimai.tools import Permission, Tool, ToolContext, ToolResult
from dekimai.tools.paths import OutsideWorkspaceError, resolve_inside

MAX_CHARS = 4000
"""一度に返す文字数の上限（文脈を守るため）。"""


def _run(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    try:
        path = resolve_inside(ctx.settings.workspace_dir, str(args.get("path", "")))
    except OutsideWorkspaceError as e:
        return ToolResult(ok=False, error=str(e))
    if not path.is_file():
        return ToolResult(ok=False, error="ファイルがありません")
    text = path.read_text(encoding="utf-8", errors="replace")
    return ToolResult(ok=True, output=text[:MAX_CHARS], total_chars=len(text) if len(text) > MAX_CHARS else None)


TOOL = Tool(
    name="read_file",
    description="作業フォルダの中のファイルを読む",
    parameters={
        "type": "object",
        "properties": {"path": {"type": "string", "description": "作業フォルダからの相対パス"}},
        "required": ["path"],
    },
    permission=Permission.AUTO,
    run=_run,
    hints=("読んで", "開いて", "ファイル", "作業フォルダ", "中身"),
)

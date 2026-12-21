"""作業フォルダの中のファイルを消す。確認待ちを経由する。"""

from __future__ import annotations

from typing import Any

from dekimai.tools import Permission, Tool, ToolContext, ToolResult
from dekimai.tools.paths import OutsideWorkspaceError, resolve_inside


def _run(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """承認された後にだけ呼ばれる。道具係が確認待ちを経由させる。"""
    try:
        path = resolve_inside(ctx.settings.workspace_dir, str(args.get("path", "")))
    except OutsideWorkspaceError as e:
        return ToolResult(ok=False, error=str(e))
    if not path.is_file():
        return ToolResult(ok=False, error="ファイルがありません")
    path.unlink()
    return ToolResult(ok=True, output="消しました")


TOOL = Tool(
    name="delete_file",
    description="作業フォルダの中のファイルを消す（持ち主の承認が要る）",
    parameters={
        "type": "object",
        "properties": {"path": {"type": "string", "description": "作業フォルダからの相対パス"}},
        "required": ["path"],
    },
    permission=Permission.CONFIRM,
    run=_run,
    hints=("消して", "消す", "削除", "捨てて"),
)

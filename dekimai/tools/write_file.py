"""作業フォルダの中に書く。上書き前に元の版を残す。"""

from __future__ import annotations

import shutil
from datetime import datetime
from typing import Any

from dekimai.mailbox import write_atomic
from dekimai.tools import Permission, Tool, ToolContext, ToolResult
from dekimai.tools.paths import OutsideWorkspaceError, resolve_inside

VERSIONS_DIR = ".versions"


def _run(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    rel = str(args.get("path", ""))
    if rel.split("/")[0] == VERSIONS_DIR:
        return ToolResult(ok=False, error="その場所には書けません")
    try:
        path = resolve_inside(ctx.settings.workspace_dir, rel)
    except OutsideWorkspaceError as e:
        return ToolResult(ok=False, error=str(e))
    if path.exists():
        versions = ctx.settings.workspace_dir / VERSIONS_DIR
        versions.mkdir(parents=True, exist_ok=True)
        backup = versions / f"{path.name}.{datetime.now():%Y%m%d%H%M%S%f}"
        shutil.copy2(path, backup)
    write_atomic(path, str(args.get("content", "")))
    return ToolResult(ok=True, output=f"{rel} に書きました")


TOOL = Tool(
    name="write_file",
    description="作業フォルダの中にファイルを書く（上書き前の版は残る）",
    parameters={
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "作業フォルダからの相対パス"},
            "content": {"type": "string"},
        },
        "required": ["path", "content"],
    },
    permission=Permission.AUTO,
    run=_run,
    hints=("書いて", "作って", "保存", "ファイル", "作業フォルダ"),
)

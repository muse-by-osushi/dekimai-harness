"""作業フォルダの中のファイルを消す。確認待ちを経由する。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from dekimai.tools import Permission, Tool, ToolContext, ToolResult
from dekimai.tools.paths import OutsideWorkspaceError, resolve_inside


def file_stamp(path: Path) -> list[int]:
    """ファイルが同じ中身のままかを見分ける印（大きさ、更新時刻など）。確認で見せたときと、消す直前とで比べる。"""
    st = path.stat()
    return [st.st_ino, st.st_size, st.st_mtime_ns]


def changed_since(workspace: Path, relative: str, shown: list[int]) -> bool:
    """確認で見せたときから、ファイルが変わったか。無くなった、調べられないときも True。"""
    try:
        return file_stamp(resolve_inside(workspace, relative)) != shown
    except OSError:
        return True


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


DELETE_WORDS: tuple[str, ...] = (
    "消し", "消す", "消せ", "消去", "削除", "捨て", "すてて", "処分", "破棄", "除去", "取り除", "取りのぞ",
    "抹消", "撤去", "delete", "remove",
)
"""それだけで「消して」と頼んでいると分かる言葉。言い換えも広く拾う（「消して」と言わない頼み方でも見せるため）。"""

NOT_NEEDED_WORDS: tuple[str, ...] = ("不要", "用済み", "必要ない", "必要なくな", "使わない", "使わなくな")
"""「もう使わない」の意味の言葉。「返事は不要」のように消す話でないことも多いので、ファイルの名前と一緒のときだけ数える。"""

_FILE_RE = re.compile(r"[\w\-]+\.[A-Za-z][A-Za-z0-9]{0,5}(?![A-Za-z0-9])")


def names_file(text: str) -> bool:
    """手紙がファイルを指しているか（old.md のような名前か、「ファイル」の言葉がある）。"""
    return "ファイル" in text or bool(_FILE_RE.search(text))


def asks_delete(text: str) -> bool:
    """手紙がファイルを消すように頼んでいるか。見張りが「呼び方を 1 回伝える」かを決めるのに使う。"""
    lowered = text.lower()
    return names_file(text) and any(w.lower() in lowered for w in DELETE_WORDS)


def _not_needed_score(text: str) -> int:
    return 1 if names_file(text) and any(w in text for w in NOT_NEEDED_WORDS) else 0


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
    hints=DELETE_WORDS,
    extra_score=_not_needed_score,
)

"""作業フォルダの外に出ないための確認。"""

from __future__ import annotations

from pathlib import Path


class OutsideWorkspaceError(PermissionError):
    """作業フォルダの外を指したときに投げる。"""


def resolve_inside(workspace: Path, relative: str) -> Path:
    """作業フォルダからの相対パスを、実体を確かめてから絶対パスにする。

    ``..`` やシンボリックリンクで外に出るものは OutsideWorkspaceError。
    絶対パスも受け付けない。
    """
    if Path(relative).is_absolute():
        raise OutsideWorkspaceError(f"絶対パスは使えません: {relative}")
    base = workspace.resolve()
    target = (base / relative).resolve()
    if target != base and base not in target.parents:
        raise OutsideWorkspaceError(f"作業フォルダの外です: {relative}")
    return target

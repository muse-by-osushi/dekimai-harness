"""道具係: 許可リストにある道具だけを実行する。

- 道具は 1 道具 1 ファイル（説明、引数の形、権限の段階）で足す。
- シェルの実行はデキマイに持たせない。
- 外に送る道具（ネットへの送信、投稿など）は、最初は入れない。
- ページを読む「読む手」は道具ではなく、見張りが代わりに取る（``dekimai/reader.py``）。
- 取り返しのつかない操作（削除など）は確認待ちに回し、持ち主の承認まで実行しない。
- 読み書きの前に、パスの実体が作業フォルダの中かを道具係が確かめる（モデルに頼まない）。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Permission(str, Enum):
    """権限の段階。"""

    AUTO = "auto"
    """すぐ実行してよい。"""
    CONFIRM = "confirm"
    """確認待ちに回し、持ち主の承認ファイルが置かれるまで実行しない。"""


@dataclass
class ToolContext:
    """道具が使ってよいものだけを渡す。"""

    settings: Any
    """``dekimai.config.Settings``。"""
    memory: Any = None
    """``dekimai.memory.MemoryStore``。"""
    task_id: str | None = None
    read_happened: bool = False
    """この手紙の回にページを読んだか。読んだ回の MEMO は保存しない。"""


@dataclass
class ToolResult:
    ok: bool
    output: Any = None
    error: str | None = None
    pending_confirm_id: str | None = None
    """確認待ちに回したときの番号。"""


@dataclass(frozen=True)
class Tool:
    """1 つの道具の定義。"""

    name: str
    description: str
    """モデルに見せる説明（日本語、短く）。"""
    parameters: dict[str, Any]
    """引数の JSON スキーマ。"""
    permission: Permission
    run: Callable[[ToolContext, dict[str, Any]], ToolResult] = field(compare=False)
    modes: tuple[str, ...] = ("sagyo",)
    """見せてよいモード。"""

    def as_openai_tool(self) -> dict[str, Any]:
        """OpenAI 形式の tools の 1 項目にする（native_tools のモデル用）。"""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


def all_tools() -> list[Tool]:
    """許可リスト。ここに載っている道具だけが使える。"""
    from dekimai.tools import (
        ask_muse,
        calc,
        delete_file,
        memo_propose,
        memo_search,
        now,
        read_file,
        write_file,
    )

    return [
        memo_search.TOOL,
        memo_propose.TOOL,
        read_file.TOOL,
        write_file.TOOL,
        now.TOOL,
        calc.TOOL,
        ask_muse.TOOL,
        delete_file.TOOL,
    ]


def get_tool(name: str) -> Tool | None:
    """名前から道具を引く。許可リストに無ければ None。"""
    return next((t for t in all_tools() if t.name == name), None)


def select_tools(mode: str, task_hint: str = "", limit: int = 5) -> list[Tool]:
    """そのモードとタスクで見せる道具を選ぶ。

    小さいモデルは道具が多いと選び間違えるので、窓口モードは 2 個まで、
    作業モードもタスクに関係する ``limit`` 個までにする。

    TODO: タスクに関係する道具の選び方（今は許可リストの先頭から）。
    """
    cap = 2 if mode == "madoguchi" else limit
    return [t for t in all_tools() if mode in t.modes][:cap]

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
    letter_id: str | None = None
    """今処理している手紙の番号（兄に聞くときの reply_to に使う）。"""
    mailbox: Any = None
    """``dekimai.mailbox.Mailbox``（兄に聞く道具が手紙を置くのに使う）。"""
    sender_note: str | None = None
    """兄への質問の手紙がそのまま返事になるときに、頭に付ける注記（差出人と署名の食い違い）。"""


@dataclass
class ToolResult:
    ok: bool
    output: Any = None
    error: str | None = None
    pending_confirm_id: str | None = None
    """確認待ちに回したときの番号。"""
    sent_letter_id: str | None = None
    """兄に聞く道具が置いた質問の手紙の番号。タスクは兄待ちになる。"""
    memo_line: str | None = None
    """メモに書いたときの、書いた行。"""
    total_chars: int | None = None
    """道具が長い結果を切って返したときの、切る前の字数。切っていなければ None。"""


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
    hints: tuple[str, ...] = ()
    """手紙にこの言葉があれば、この道具を優先して見せる。"""
    extra_score: Callable[[str], int] | None = field(default=None, compare=False)
    """hints の言葉だけでは決められない手がかり（言葉の組み合わせなど）を数える関数。"""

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

    # 手紙に関係する道具が無いときは、この順で見せる
    return [
        memo_search.TOOL,
        now.TOOL,
        calc.TOOL,
        ask_muse.TOOL,
        write_file.TOOL,
        read_file.TOOL,
        memo_propose.TOOL,
        delete_file.TOOL,
    ]


def get_tool(name: str) -> Tool | None:
    """名前から道具を引く。許可リストに無ければ None。"""
    return next((t for t in all_tools() if t.name == name), None)


def tool_score(tool: Tool, task_hint: str) -> int:
    """手紙（task_hint）に道具の hints がいくつ出てくるか（英字は大文字小文字を区別しない）。"""
    text = task_hint.lower()
    score = sum(1 for h in tool.hints if h and h.lower() in text)
    if tool.extra_score is not None:
        score += tool.extra_score(task_hint)
    return score


def select_tools(mode: str, task_hint: str = "", limit: int = 5, prefer: tuple[str, ...] = (),
                 hide: frozenset[str] = frozenset()) -> list[Tool]:
    """そのモードとタスクで見せる道具を選ぶ。

    小さいモデルは道具が多いと選び間違えるので、窓口モードは 2 個まで、
    作業モードもタスクに関係する ``limit`` 個までにする。

    選び方: 手紙に hints の言葉が出てくる道具を先に（多い順）、残りは許可リストの順で埋める。
    見せる順番は許可リストの順に戻す（毎回並びが変わらないように）。
    ``prefer`` の道具は、手紙の言葉とは別に 1 点足す（作業フォルダのファイルを名指しした手紙のファイルの道具など）。
    ``hide`` の道具は、選ぶ前に外す（コンソールの試作で、届かない兄への質問を見せないため）。
    """
    cap = 2 if mode == "madoguchi" else limit
    candidates = [t for t in all_tools() if mode in t.modes and t.name not in hide]
    order = {t.name: i for i, t in enumerate(candidates)}
    ranked = sorted(candidates, key=lambda t: (-(tool_score(t, task_hint) + (t.name in prefer)), order[t.name]))
    chosen = ranked[:cap]
    return sorted(chosen, key=lambda t: order[t.name])


def render_tools(tools: list[Tool]) -> str:
    """文脈に入れる「使える道具」の説明。TOOL の行で呼ぶモデル向け。"""
    if not tools:
        return ""
    lines = ["## 使える道具", 'TOOL: {"name": 道具の名前, "arguments": {...}} の 1 行で呼びます。ここに無い道具は使えません。']
    for t in tools:
        args = ", ".join(t.parameters.get("properties", {}).keys())
        lines.append(f"- {t.name}: {t.description}（引数: {args or 'なし'}）")
    return "\n".join(lines)

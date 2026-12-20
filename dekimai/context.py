"""文脈組み立て: 決まりごと、選んだメモ、手紙、タスクの経過を短く束ねる。

メモ全文を毎回入れる暫定版のやり方をやめ、``memory.select_memo_lines`` の 3 段
（常駐・普通・一時）で選んだ行だけを、``m<行番号>: 中身`` の形で渡す。
合計はモデル設定の文脈上限の 7 割を超えないように削る。

ページを読んだ回は、ページの本文（``reader.page_message``）を手紙の後に足す。
本文は会話の履歴にも記録にも残さない。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dekimai.config import Mode, ModelConfig
from dekimai.mailbox import Letter

BUDGET_RATIO = 0.7
"""文脈上限のうち、組み立てに使ってよい割合。"""


def estimate_tokens(text: str) -> int:
    """トークン数のおおまかな見積もり。

    日本語は 1 文字 1 トークン前後、英数字は 4 文字 1 トークン前後として数える。
    TODO: 実際のトークン数（API の usage）と比べて係数を直す。
    """
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    return (len(text) - ascii_chars) + ascii_chars // 4 + 1


def render_memo(lines: list[Any]) -> str:
    """選んだメモを、根拠の番号つきの文にする。"""
    return "\n".join(f"{x.id}: {x.text}" for x in lines)


def load_prompt(prompts_dir: Path, mode: Mode) -> str:
    """モードの決まりごと（prompts/<mode>.md）を読む。"""
    return (prompts_dir / f"{mode}.md").read_text(encoding="utf-8")


@dataclass
class ContextBuilder:
    model: ModelConfig
    prompts_dir: Path
    memory: Any
    """``dekimai.memory.MemoryStore``。"""

    @property
    def budget(self) -> int | None:
        if self.model.context_limit is None:
            return None
        return int(self.model.context_limit * BUDGET_RATIO)

    def build(
        self,
        letter: Letter,
        mode: Mode,
        task_notes: str = "",
        tools_text: str = "",
    ) -> list[dict[str, Any]]:
        """モデルに渡す messages を作る。

        順番: 決まりごと → 選んだメモ → 使える道具 → タスクの経過 → 手紙（→ ページの本文）。
        予算を超えたら、タスクの経過の古い方から削る。メモは選ぶ段階で上限を守っている。

        TODO: 削り方を実装する。
        """
        raise NotImplementedError

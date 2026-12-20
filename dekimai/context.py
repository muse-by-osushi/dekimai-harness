"""文脈組み立て: 決まりごと、関係するメモだけ、手紙、タスクの経過を短く束ねる。

メモ全文を毎回入れる暫定版のやり方をやめ、いつも入れる核と、手紙の言葉で引いた
関係する行（上限 10 行程度）だけを渡す。合計はモデル設定の文脈上限の 7 割を超えないように削る。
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

        順番: 決まりごと → 核のメモ → 関係するメモ → 使える道具 → タスクの経過 → 手紙。
        予算を超えたら、タスクの経過の古い方、関係するメモの下の方から削る。

        TODO: 削り方を実装する。
        """
        raise NotImplementedError

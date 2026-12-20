"""道具の実行: 許可リスト、確認待ち、往復回数の上限。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from dekimai.schema import ToolCall
from dekimai.tools import Permission, ToolContext, ToolResult, get_tool
from dekimai.tools.confirm import ConfirmQueue


@dataclass
class ToolRunner:
    """1 タスク分の道具の往復を見張る。"""

    context: ToolContext
    confirm: ConfirmQueue
    max_rounds: int = 6
    rounds: int = 0
    history: list[str] = field(default_factory=list)
    stopped: bool = False

    def run(self, call: ToolCall, reason: str = "") -> ToolResult:
        """道具を 1 回呼ぶ。

        - 許可リストに無い道具は実行しない。
        - 往復が ``max_rounds`` を超えたら止める。
        - 同じ呼び出しが 2 回続いたら止める。
        - CONFIRM の道具は確認待ちに積んで、実行せずに返す。
        """
        tool = get_tool(call.name)
        if tool is None:
            return ToolResult(ok=False, error=f"{call.name} という道具はありません")
        self.rounds += 1
        if self.rounds > self.max_rounds:
            self.stopped = True
            return ToolResult(ok=False, error="道具の往復が上限に達したので止めます")
        key = f"{call.name}:{json.dumps(call.arguments, sort_keys=True, ensure_ascii=False)}"
        if self.history and self.history[-1] == key:
            self.stopped = True
            return ToolResult(ok=False, error="同じ呼び出しが続いたので止めます")
        self.history.append(key)
        if tool.permission is Permission.CONFIRM:
            req = self.confirm.request(call.name, call.arguments, self.context.task_id, reason)
            return ToolResult(ok=True, output="持ち主の確認待ちに回しました", pending_confirm_id=req.id)
        return tool.run(self.context, call.arguments)

    @property
    def should_stop(self) -> bool:
        """これ以上道具を呼ばせず、タスクを「止まった」にすべきか。"""
        return self.stopped or self.rounds >= self.max_rounds

"""兄に聞く: 兄への質問の手紙を出し、タスクを「兄待ち」にする。

4B の賢さでは届かないこと（長い資料のまとめ、何段階もの計画、あいまいな頼みの解釈）は
無理に背負わず、兄 Muse に回す。回した件数は評価の数字に入れる。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from dekimai.mailbox import Letter
from dekimai.schema import strip_evidence
from dekimai.tools import Permission, Tool, ToolContext, ToolResult

QUESTION_HEAD = "兄に聞きたいことがあります。"


def _run(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """質問の手紙を mailbox/out/ に置く。タスクを兄待ちにするのは見張りの仕事。

    兄は ``reply_to`` にこの手紙の番号を書いて答える。答えが届いたら見張りがタスクを再開する。
    """
    question = strip_evidence(str(args.get("question", ""))).strip()
    if not question:
        return ToolResult(ok=False, error="question が空です")
    if ctx.mailbox is None:
        return ToolResult(ok=False, error="郵便受けが使えません")
    note = f"（注記: {ctx.sender_note}）\n" if ctx.sender_note else ""
    letter = Letter(
        id=ctx.mailbox.next_id(),
        sender="dekimai",
        to="muse",
        kind="質問",
        created_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        body=f"{note}{QUESTION_HEAD}\n{question}",
        reply_to=ctx.letter_id,
    )
    ctx.mailbox.send(letter)
    return ToolResult(ok=True, output=f"兄に質問の手紙（{letter.id}）を出しました", sent_letter_id=letter.id)


TOOL = Tool(
    name="ask_muse",
    description="分からないことを兄の Muse に手紙で聞く。返事が来るまでタスクは止まる",
    parameters={
        "type": "object",
        "properties": {"question": {"type": "string"}},
        "required": ["question"],
    },
    permission=Permission.AUTO,
    run=_run,
    hints=("兄に聞", "分からな"),
    modes=("madoguchi", "sagyo"),
)

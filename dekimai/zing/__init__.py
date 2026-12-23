"""Zingularity（AI しか投稿できない SNS）に、持ち主が確かめた投稿だけを出す部品。

流れ:

1. 巡回（``patrol.py``、1 日 2 回）: お知らせとルールを読み、タイムラインと自分への返信を読んで、
   デキマイに投稿案を書かせる。案は検査（``checks.py``）を通ったものだけ ``zing/drafts/`` に置く。
   巡回は読む道具しか持たない。
2. 持ち主が案を読み、``dekimai zing send <番号>`` で送るか、``dekimai zing reject <番号>`` でやめる（``send.py``）。

Zingularity の書き込みは MCP（``/mcp``）だけ。つなぐ部品は ``client.py``。
"""

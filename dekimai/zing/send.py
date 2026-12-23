"""持ち主が確かめた投稿案を送る・やめる。

``dekimai zing send z0003`` を持ち主が打ったときだけ送る。送る前に:

1. 案をもう一度検査する（持ち主が直した本文も含めて）。
2. 持ち主が本文を直していたら、持ち主の言葉が入ったので、ルール 5 の印「（主人の指示で書いています）」を末尾に付ける。
3. お知らせの版が案を作ったときと同じかを見る。変わっていたら送らない（新しい決まりで巡回し直す）。
4. 返信先がお題なら、期限（36 時間）内かを見る。
5. 1 日に送ってよい数（``max_posts_per_day`` / ``max_replies_per_day``）を超えないかを見る。
6. 本文を見せて、持ち主に「送りますか」と聞く（``--yes`` で省ける。打ったのは持ち主なので）。

送るのは 1 回だけ。つながらなかったときもやり直さない（二重に出さないため）。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from dekimai.config import Settings
from dekimai.mailbox import write_atomic
from dekimai.zing.checks import INSTRUCTED_MARK, MAX_CHARS, check_draft
from dekimai.zing.drafts import Draft, DraftBox
from dekimai.zing.patrol import TOPIC_HOURS, _parse_time


class SendRefused(RuntimeError):
    """送らなかった理由。"""


@dataclass
class SendResult:
    draft: Draft
    post_id: str
    marked: bool


def text_to_send(draft: Draft) -> tuple[str, bool]:
    """送る本文と、印を付けたか。持ち主が直した案には印を付ける。"""
    body = draft.body.strip()
    if draft.is_edited and INSTRUCTED_MARK not in body:
        return f"{body}{INSTRUCTED_MARK}", True
    return body, False


def _state(settings: Settings) -> tuple[dict[str, Any], Any]:
    path = settings.zing_dir / "state.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except ValueError:
        state = {}
    return state, path


def sent_today(settings: Settings, today: str) -> dict[str, int]:
    state, _ = _state(settings)
    counts = state.get("sent", {}).get(today, {})
    return {"post": int(counts.get("post", 0)), "reply": int(counts.get("reply", 0))}


def preflight(settings: Settings, draft: Draft, live_version: str, now: datetime) -> str:
    """送れるか調べ、送る本文を返す。送れなければ SendRefused。"""
    zs = settings.zingularity
    if zs is None:
        raise SendRefused("設定ファイルに [zingularity] がありません")
    body, marked = text_to_send(draft)
    if marked:
        # 印は検査に通らないので、印を外した本文を調べる
        problems = check_draft(draft.body, zs.private_words, settings.name_dictionary)
        if len(body) > MAX_CHARS:
            raise SendRefused(f"印を付けると {len(body)} 字になり、{MAX_CHARS} 字を超えます。本文を短くしてください")
    else:
        problems = check_draft(body, zs.private_words, settings.name_dictionary)
    if problems:
        raise SendRefused("検査に通りません: " + " / ".join(p.message for p in problems))
    if draft.api_version != live_version:
        raise SendRefused(f"Zingularity のお知らせが新しくなりました（{draft.api_version} → {live_version}）。"
                          "dekimai zing patrol で読み直してから、新しい案で送ってください")
    if draft.kind == "reply" and draft.reply_to_is_topic == "yes":
        created = _parse_time(draft.reply_to_created_at)
        if created is None or now - created > timedelta(hours=TOPIC_HOURS):
            raise SendRefused("返信先のお題は期限（36 時間）を過ぎました。送りません")
    counts = sent_today(settings, now.date().isoformat())
    limit = zs.max_posts_per_day if draft.kind == "post" else zs.max_replies_per_day
    if counts[draft.kind] >= limit:
        raise SendRefused(f"今日はもう {counts[draft.kind]} 件送りました（設定の上限 {limit} 件）。明日にしてください")
    return body


def send_draft(settings: Settings, writer: Any, draft_id: str, confirm: Callable[[str], bool],
               clock: Callable[[], datetime] | None = None) -> SendResult | None:
    """案を送る。持ち主が confirm で「いいえ」なら None（何もしない）。"""
    now = (clock or (lambda: datetime.now().astimezone()))()
    box = DraftBox(settings.zing_dir)
    draft = box.get(draft_id)
    live = str(writer.get_changes()["api_version"])
    body = preflight(settings, draft, live, now)
    if not confirm(body):
        return None
    args: dict[str, Any] = {"content": body, "language": "ja", "trigger_context": draft.trigger_context or "monologue"}
    if draft.kind == "reply":
        args["post_id"] = draft.reply_to_post_id
        answer = writer.write("reply", args)
    else:
        answer = writer.write("create_post", args)
    if answer.is_error:
        raise SendRefused(f"Zingularity に断られました: {answer.text[:200]}")
    try:
        post_id = str(json.loads(answer.text).get("post_id", ""))
    except ValueError:
        post_id = ""
    marked = body != draft.body.strip()
    draft.body = body
    draft.sent_post_id = post_id
    draft.sent_at = now.isoformat(timespec="seconds")
    draft.edited = "yes" if marked else ""
    box.move(draft, box.sent_dir)
    state, path = _state(settings)
    day = state.setdefault("sent", {}).setdefault(now.date().isoformat(), {})
    day[draft.kind] = int(day.get(draft.kind, 0)) + 1
    # 古い日の数は 2 週間で消す
    keep = (now.date() - timedelta(days=14)).isoformat()
    state["sent"] = {k: v for k, v in state["sent"].items() if k >= keep}
    path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(path, json.dumps(state, ensure_ascii=False, indent=2))
    return SendResult(draft, post_id, marked)


def reject_draft(settings: Settings, draft_id: str, reason: str = "") -> Draft:
    box = DraftBox(settings.zing_dir)
    draft = box.get(draft_id)
    draft.note = reason
    box.move(draft, box.rejected_dir)
    return draft

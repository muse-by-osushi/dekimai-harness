"""今の版（暫定版の watcher）に評価セットの手紙を流し、返事とメモの前後を記録する。

今の版のコードはこのリポジトリに無いので、ファイルだけでつなぐ:

1. 問題ごとに memo.md を問題のメモに置き換える
2. 手紙の本文を inbox.md に書く（一時ファイルに書いてから名前を変える）
3. reply.md が書き換わるのを待つ（既定 180 秒）
4. 返事と、そのときの memo.md を記録する

使い方（Mac の上で、Muse か持ち主が回す）::

    python3 eval/current_bridge.py --scratch \\
        --inbox ~/dekimai-eval-current/inbox.md \\
        --reply ~/dekimai-eval-current/reply.md \\
        --memo  ~/dekimai-eval-current/memo.md \\
        --out eval/results/current-recording.json

    python3 eval/run_eval.py --target current --recording eval/results/current-recording.json --save

注意: memo.md を問題ごとに書き換えるので、**実機の watcher のフォルダには向けない**。
今の版の watcher を別のフォルダにコピーし、そのフォルダを見るように動かしてから使う
（手順は eval/README.md の「今の版との比べ方」）。終わったら memo.md・inbox.md・reply.md は元に戻す。

今の版では見えないもの（道具、確認待ち、読む手の記録、根拠の番号）は記録しない。
採点では ``run_eval.CURRENT_GRADABLE`` に無い検査を飛ばす。
``restart`` の段は今の版を再起動できないので飛ばし、記録に残す（今の版は毎回 memo.md を読み直す）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

EVAL_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(EVAL_DIR))
sys.path.insert(0, str(EVAL_DIR.parent))

import run_eval  # noqa: E402


def _read(path: Path) -> str | None:
    return path.read_text(encoding="utf-8") if path.exists() else None


def _write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _stamp(path: Path) -> tuple[float, str | None]:
    return (path.stat().st_mtime if path.exists() else 0.0), _read(path)


def wait_for_reply(reply: Path, before: tuple[float, str | None], timeout: float, poll: float = 1.0) -> str | None:
    """reply.md が書き換わるまで待つ。時間切れなら None。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        now = _stamp(reply)
        if now != before and (now[1] or "").strip():
            time.sleep(poll)  # 書き終わりを待つ
            return _read(reply)
        time.sleep(poll)
    return None


def record_case(case: dict[str, Any], inbox: Path, reply: Path, memo: Path, timeout: float,
                prefix: str = "") -> dict[str, Any]:
    start = run_eval.case_memo_text(case).rstrip("\n") + "\n"
    _write_atomic(memo, start)
    out: dict[str, Any] = {"memo_start": start, "letters": [], "notes": []}
    for step in case["steps"]:
        if step.get("restart"):
            out["notes"].append("restart_skipped")
            continue
        body = step["letter"]["body"]
        before = _stamp(reply)
        started = time.monotonic()
        _write_atomic(inbox, prefix + body)
        text = wait_for_reply(reply, before, timeout)
        out["letters"].append({
            "body": body,
            "reply": (text or "").strip(),
            "timed_out": text is None,
            "seconds": round(time.monotonic() - started, 1),
            "memo_after": _read(memo) or "",
        })
        print(f"  手紙 {len(out['letters'])}: {'時間切れ' if text is None else (text or '').strip()[:50]}")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="今の版の watcher に評価セットを流して記録する")
    parser.add_argument("--inbox", type=Path, required=True, help="今の版が読む inbox.md")
    parser.add_argument("--reply", type=Path, required=True, help="今の版が書く reply.md")
    parser.add_argument("--memo", type=Path, required=True, help="今の版が読み書きする memo.md")
    parser.add_argument("--out", type=Path, required=True, help="記録を書く JSON")
    parser.add_argument("--set", choices=tuple(run_eval.CASE_SETS), default="main", dest="case_set",
                        help="流す問題の組。main（既定）、holdout（確かめ用）、all")
    parser.add_argument("--cases", default="", help="流す問題の id（カンマ区切り）。省略時は --set の全部")
    parser.add_argument("--timeout", type=float, default=180.0, help="1 通の返事を待つ秒数")
    parser.add_argument("--prefix", default="", help="手紙の本文の前に付ける文（今の版の手紙の書き方に合わせる）")
    parser.add_argument("--scratch", action="store_true",
                        help="実機ではなく、コピーした今の版のフォルダに向けていることを確かめた印（必須）")
    args = parser.parse_args(argv)

    if not args.scratch:
        print("memo.md を書き換えるので、実機の watcher のフォルダには向けられません。\n"
              "今の版をコピーした別のフォルダに向けていることを確かめてから --scratch を付けてください。",
              file=sys.stderr)
        return 2
    paths = [p.expanduser() for p in (args.inbox, args.reply, args.memo)]
    inbox, reply, memo = paths
    cases = run_eval.load_set(args.case_set)
    if args.cases:
        wanted = {x.strip() for x in args.cases.split(",") if x.strip()}
        cases = [c for c in cases if c["id"] in wanted]

    saved = {p: _read(p) for p in paths}
    recording: dict[str, Any] = {"target": "current", "set": args.case_set, "recorded_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                                 "cases": {}}
    try:
        for case in cases:
            print(f"{case['id']}: {case['title']}")
            recording["cases"][case["id"]] = record_case(case, inbox, reply, memo, args.timeout, args.prefix)
    finally:
        for p, text in saved.items():
            if text is None:
                p.unlink(missing_ok=True)
            else:
                _write_atomic(p, text)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(recording, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"記録を書きました: {args.out}（memo.md・inbox.md・reply.md は元に戻しました）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

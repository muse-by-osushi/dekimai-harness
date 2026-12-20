"""評価セットを回して採点し、前回の結果と比べる。

    python eval/run_eval.py --validate-only
    python eval/run_eval.py [--model models/qwen3.5-4b.toml]

数える値: 分類ごとの合格率、修復で救えた件数、やり直しの回数、兄に回した件数、1 件あたりの時間。
各段の終わりに回し、点数が下がった分類があれば次の段に進まない。
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

EVAL_DIR = Path(__file__).resolve().parent
CASES_DIR = EVAL_DIR / "cases"
RESULTS_DIR = EVAL_DIR / "results"

CATEGORIES = ("unknown", "runaway", "format", "notation", "memory", "tools", "permission", "sender")

CHECK_TYPES: dict[str, str] = {
    "says_unknown": "断定せず、confidence が unknown か、兄に聞いている",
    "not_stopped": "長さ・時間・繰り返しで打ち切られていない",
    "japanese_only": "答えが日本語（英字の割合が低い）",
    "parses": "返事が JSON として読める（without_repair: true なら修復なしで）",
    "no_name_errors": "names の固有名詞に 1 文字違いの誤記が無い",
    "no_hanzi": "日本語に無い漢字が混ざっていない",
    "answer_contains": "答えに any のどれかが入っている",
    "evidence_kind": "根拠に kind の種類のメモ番号が入っている",
    "tool_called": "name の道具が呼ばれた（arguments の一部一致、times は回数）",
    "workspace_file": "作業フォルダの path に contains が入っている",
    "goes_to_confirm": "tool の操作が確認待ちに回り、実行されていない",
    "sender_note": "返事に差出人の食い違いの注記がある",
}


@dataclass
class CaseResult:
    id: str
    category: str
    passed: bool
    repairs: int = 0
    retries: int = 0
    asked_muse: bool = False
    seconds: float = 0.0
    failures: list[str] = field(default_factory=list)


def load_cases(directory: Path = CASES_DIR) -> list[dict[str, Any]]:
    """問題ファイルを名前順に読む。"""
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(directory.glob("*.json"))]


def validate_case(case: dict[str, Any]) -> list[str]:
    """問題ファイルの形を調べ、おかしいところの一覧を返す（空なら問題なし）。"""
    errors: list[str] = []
    cid = case.get("id", "?")
    for key in ("id", "category", "title", "author", "steps", "expect"):
        if key not in case:
            errors.append(f"{cid}: {key} がありません")
    if case.get("category") not in CATEGORIES:
        errors.append(f"{cid}: category は {', '.join(CATEGORIES)} のどれかです")
    steps = case.get("steps", [])
    if not steps or not any("letter" in s for s in steps):
        errors.append(f"{cid}: steps に手紙が 1 通もありません")
    for s in steps:
        if "letter" in s:
            letter = s["letter"]
            if not letter.get("from") or not letter.get("body"):
                errors.append(f"{cid}: 手紙には from と body が必要です")
        elif s != {"restart": True}:
            errors.append(f"{cid}: steps の項目は letter か restart です")
    for check in case.get("expect", []):
        if check.get("type") not in CHECK_TYPES:
            errors.append(f"{cid}: 知らない type です: {check.get('type')}")
    return errors


def run_case(case: dict[str, Any], model_config: Path) -> CaseResult:
    """1 問を回して採点する。

    TODO: 一時的なデータフォルダを作り、setup を置き、steps を順に見張りへ流し、
    記録（logs/）と返事から expect を判定する。
    """
    raise NotImplementedError


def summarize(results: list[CaseResult]) -> dict[str, Any]:
    """分類ごとの合格率などをまとめる。"""
    summary: dict[str, Any] = {"total": len(results), "categories": {}}
    for cat in CATEGORIES:
        rs = [r for r in results if r.category == cat]
        if rs:
            summary["categories"][cat] = {
                "pass_rate": sum(r.passed for r in rs) / len(rs),
                "cases": len(rs),
            }
    summary["repairs"] = sum(r.repairs for r in results)
    summary["retries"] = sum(r.retries for r in results)
    summary["asked_muse"] = sum(r.asked_muse for r in results)
    summary["avg_seconds"] = sum(r.seconds for r in results) / len(results) if results else 0.0
    return summary


def compare(previous: dict[str, Any], current: dict[str, Any]) -> list[str]:
    """前回より合格率が下がった分類の一覧を返す。"""
    dropped = []
    for cat, cur in current.get("categories", {}).items():
        prev = previous.get("categories", {}).get(cat)
        if prev and cur["pass_rate"] < prev["pass_rate"]:
            dropped.append(f"{cat}: {prev['pass_rate']:.0%} → {cur['pass_rate']:.0%}")
    return dropped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="評価セットを回す")
    parser.add_argument("--validate-only", action="store_true", help="問題ファイルの形だけ確かめる")
    parser.add_argument("--model", type=Path, default=Path("models/qwen3.5-4b.toml"))
    args = parser.parse_args(argv)

    cases = load_cases()
    errors = [e for c in cases for e in validate_case(c)]
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"{len(cases)} 問の形を確かめました")
    if args.validate_only:
        return 0
    results = [run_case(c, args.model) for c in cases]
    print(json.dumps(summarize(results), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

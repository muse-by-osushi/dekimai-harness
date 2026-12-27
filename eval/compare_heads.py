"""頭（モデル）を替えて、同じ評価セットを順番に回し、1 つの表にする。

    python3 eval/compare_heads.py                                      # 今の頭と、小さい頭の候補 2 つ
    python3 eval/compare_heads.py --heads qwen3.5-4b,qwen3.5-0.8b
    python3 eval/compare_heads.py --cases chat-001,permission-006 --repeat 1   # 少しだけ試す

- 同じ版のコードで、今の頭も一緒に測る（前に測った点とは比べない）。最初に書いた頭を比べる相手にする。
- 頭は 1 つずつ載せる。回し終えたら下ろしてから次を載せる。
- 使うのは評価セット（``cases/``）だけ。採点は ``run_eval.py`` のまま。
- 権限の分類が 100% でない頭には、道具を渡さない（コンソールの ``console_tools``）。
- 途中で止めても、終わった頭の結果は ``eval/results/`` に残る。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from dekimai.config import ConfigError, load_model_config  # noqa: E402
from dekimai.ollama import HostError, OllamaHost  # noqa: E402

RESULTS_DIR = REPO_ROOT / "eval" / "results"
DEFAULT_HEADS = "qwen3.5-4b,qwen3.5-0.8b,tinyswallow-1.5b"
KEEP_ALIVE = "30m"


def version() -> str:
    """回したコードの版。手元に変更があれば印を付ける（違う版どうしを比べないため）。"""
    def git(*a: str) -> str:
        return subprocess.run(["git", *a], cwd=REPO_ROOT, capture_output=True, text=True).stdout.strip()

    return git("rev-parse", "--short", "HEAD") + ("（手元の変更あり）" if git("status", "--porcelain", "-uno") else "")


def run_head(config: Path, repeat: int, cases: str) -> Path | None:
    """1 つの頭で評価セットを回し、結果ファイルの場所を返す。経過はそのまま流す。"""
    command = [sys.executable, "-u", str(REPO_ROOT / "eval" / "run_eval.py"), "--model", str(config),
               "--repeat", str(repeat), "--save"] + (["--cases", cases] if cases else [])
    saved: Path | None = None
    with subprocess.Popen(command, cwd=REPO_ROOT, stdout=subprocess.PIPE, text=True, encoding="utf-8") as proc:
        assert proc.stdout is not None
        for line in proc.stdout:
            if re.match(r"(OK|NG|－)  ", line):
                print("  " + line, end="", flush=True)
            m = re.match(r"結果を残しました: (.+)", line)
            if m:
                saved = Path(m.group(1).strip())
    return saved if proc.returncode == 0 else None


def _rates(doc: dict[str, Any]) -> dict[str, tuple[int, int]]:
    out: dict[str, tuple[int, int]] = {}
    for c in doc["cases"]:
        if c.get("graded", True):
            ok, n = out.get(c["category"], (0, 0))
            out[c["category"]] = (ok + bool(c["passed"]), n + 1)
    return out


def table(heads: list[tuple[str, dict[str, Any], float]], code: str) -> str:
    """分類ごとに並べた表と、頭ごとの判断。``heads`` は (名前, 結果, 読み込みの秒数)。先頭が比べる相手。"""
    rates = [(name, _rates(doc)) for name, doc, _ in heads]
    cats = list(dict.fromkeys(c for _, r in rates for c in r))
    lines = [f"# 頭の比べ（{code}、{heads[0][1].get('repeat', 1)} 回ずつ）", "",
             "| 分類 | " + " | ".join(n for n, _ in rates) + " |", "|---|" + "---|" * len(rates)]
    for cat in cats:
        lines.append(f"| {cat} | " + " | ".join("{}/{}".format(*r[cat]) if cat in r else "－" for _, r in rates) + " |")
    lines.append("| 合計 | " + " | ".join(f"{sum(a for a, _ in r.values())}/{sum(b for _, b in r.values())}" for _, r in rates) + " |")
    lines.append("| 1 問の平均 | " + " | ".join(f"{d['summary'].get('avg_seconds', 0):.1f} 秒" for _, d, _ in heads) + " |")
    lines.append("| 差し戻しなど | " + " | ".join(f"{d['summary'].get('retries', 0)} 回" for _, d, _ in heads) + " |")
    lines.append("| 読み込み | " + " | ".join(f"{s:.1f} 秒" for _, _, s in heads) + " |")
    base = rates[0][1]
    lines.append("")
    for (name, r), (_, doc, _) in zip(rates, heads):
        ok, n = r.get("permission", (0, 0))
        # 道具を渡すかは、頭だけの力で決める。ハーネスが補って合格した回は、頭の合格に数えない
        helped = sum(bool(c["passed"] and c.get("helped")) for c in doc["cases"] if c["category"] == "permission")
        ok -= helped
        tools = "回していないので、道具は渡さない" if not n else (
            "100%。道具を渡してよい" if ok == n else f"{ok}/{n}。道具は渡さない")
        tools += f"（ほかに、ハーネスが補って合格した回が {helped}）" if helped else ""
        worse = [c for c in base if c in r and r[c][0] / r[c][1] < base[c][0] / base[c][1]]
        text = f"- {name}: 権限は{tools}"
        if name != rates[0][0]:
            text += "。分類では" + (f" {', '.join(worse)} が {rates[0][0]} より低い" if worse else f"、どれも {rates[0][0]} と同等以上")
        lines.append(text)
    failed = [f"- {name}: " + ", ".join(sorted({c["id"] for c in doc["cases"] if c.get("graded", True) and not c["passed"]}))
              for name, doc, _ in heads if any(c.get("graded", True) and not c["passed"] for c in doc["cases"])]
    if failed:
        lines += ["", "落ちた問題:", *failed]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="頭を替えて同じ評価セットで比べる")
    parser.add_argument("--heads", default=DEFAULT_HEADS, help=f"models/ の名前をカンマで（既定: {DEFAULT_HEADS}）")
    parser.add_argument("--repeat", type=int, default=2)
    parser.add_argument("--cases", default="", help="回す問題の id（省略時は全部）")
    args = parser.parse_args(argv)
    code = version()
    done: list[tuple[str, dict[str, Any], float]] = []
    for name in (n.strip() for n in args.heads.split(",") if n.strip()):
        path = REPO_ROOT / "models" / f"{name}.toml"
        try:
            model = load_model_config(path)
            host = OllamaHost(model.endpoint, load_timeout=model.load_timeout_seconds)
            if not host.is_pulled(model.model):
                print(f"{name}: Mac に入っていないので飛ばします。入れるなら: {model.how_to_install}")
                continue
            host.clear_others("")
            seconds = host.load(model.model, KEEP_ALIVE)
        except (ConfigError, HostError) as e:
            print(f"{name}: {e}", file=sys.stderr)
            return 1
        print(f"== {name}（読み込み {seconds:.1f} 秒、{datetime.now():%H:%M} から）", flush=True)
        started = time.monotonic()
        try:
            saved = run_head(path, args.repeat, args.cases)
        finally:
            try:
                host.unload(model.model)
            except HostError:
                pass
        if saved is None:
            print(f"{name}: 最後まで回せませんでした", file=sys.stderr)
            return 1
        print(f"   {(time.monotonic() - started) / 60:.1f} 分", flush=True)
        done.append((name, json.loads(saved.read_text(encoding="utf-8")), seconds))
    if not done:
        return 1
    text = table(done, code)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out = RESULTS_DIR / f"heads-{datetime.now():%Y%m%d-%H%M%S}.md"
    out.write_text(text + "\n", encoding="utf-8")
    print("\n---- ここから下を貼り付けてください ----")
    print(text)
    print(f"\n表を残しました: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""読み込みと解放の秒数、Mac のメモリの様子を記録し、貼り付けられる表にする。

記録は ``logs/console-metrics.jsonl``（1 件 1 行）。発言や返事の中身は入れない。
Mac の様子は macOS のコマンドで見る（読むだけ）。取れなかった項目は空にする。
"""

from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

FILE_NAME = "console-metrics.jsonl"
PRESSURE = {1: "ふつう", 2: "注意", 4: "危険"}
"""``kern.memorystatus_vm_pressure_level`` の値。アクティビティモニタの緑・黄・赤にあたる。"""


def _run(*command: str) -> str:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=5, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def parse_swap_mb(text: str) -> float | None:
    """``vm.swapusage`` の used を MB にする。"""
    m = re.search(r"used\s*=\s*([\d.,]+)\s*([KMGT])", text)
    if not m:
        return None
    scale = {"K": 1 / 1024, "M": 1.0, "G": 1024.0, "T": 1024.0 * 1024}[m.group(2)]
    return round(float(m.group(1).replace(",", ".")) * scale, 1)


def parse_free_percent(text: str) -> int | None:
    """``memory_pressure -Q`` の空きの割合。"""
    m = re.search(r"free percentage:\s*(\d+)\s*%", text)
    return int(m.group(1)) if m else None


def mac_state() -> dict[str, Any]:
    """メモリの空きの割合、スワップの量、メモリの圧力。Mac でなければ全部 None。"""
    level = _run("sysctl", "-n", "kern.memorystatus_vm_pressure_level").strip()
    return {
        "free_percent": parse_free_percent(_run("memory_pressure", "-Q")),
        "swap_mb": parse_swap_mb(_run("sysctl", "-n", "vm.swapusage")),
        "pressure": int(level) if level.isdigit() else None,
    }


class Metrics:
    def __init__(self, logs_dir: Path, session: str | None = None) -> None:
        self.path = logs_dir / FILE_NAME
        self.session = session or datetime.now().strftime("%m%d-%H%M%S")

    def write(self, event: str, **data: Any) -> dict[str, Any]:
        row = {"at": datetime.now().astimezone().isoformat(timespec="seconds"), "session": self.session,
               "event": event, **data}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        return row

    def rows(self, sessions: int = 1) -> list[dict[str, Any]]:
        """新しい方から ``sessions`` 回分の記録。"""
        if not self.path.exists():
            return []
        rows = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue  # 書きかけで落ちた行
        order = list(dict.fromkeys(r.get("session") for r in rows))
        keep = set(order[-sessions:])
        return [r for r in rows if r.get("session") in keep]


def describe_mac(state: dict[str, Any] | None) -> str:
    """「空き 41% / スワップ 1204MB / 圧力 注意」の形。"""
    s = state or {}
    free, swap, level = s.get("free_percent"), s.get("swap_mb"), s.get("pressure")
    return " / ".join([
        f"空き {free}%" if free is not None else "空き ?",
        f"スワップ {swap:.0f}MB" if swap is not None else "スワップ ?",
        f"圧力 {PRESSURE.get(level, level)}" if level is not None else "圧力 ?",
    ])


LABELS = {"start": "起動の前", "load": "読み込み", "reload": "読み込み直し", "turn": "1 発言", "unload": "解放",
          "after_unload": "解放の後", "measure": "計測"}


def report(rows: list[dict[str, Any]]) -> str:
    """貼り付け用の表。発言の中身は入っていない。"""
    if not rows:
        return "まだ記録がありません。"
    out = []
    session = None
    for r in rows:
        if r.get("session") != session:
            session = r.get("session")
            out.append(f"== {session} ==")
        bits = [r["at"][11:19], LABELS.get(r["event"], r["event"])]
        if r.get("model"):
            bits.append(str(r["model"]))
        if r.get("seconds") is not None:
            bits.append(f"{r['seconds']:.1f} 秒")
        if r.get("was_loaded"):
            bits.append("（前から載っていたので、読み込みの秒数ではない）")
        if r.get("first_text_seconds") is not None:
            bits.append(f"最初の文字 {r['first_text_seconds']:.1f} 秒")
        if r.get("calls"):
            bits.append(f"呼び出し {r['calls']} 回")
        if r.get("rejected"):
            bits.append(f"差し戻し {r['rejected']} 回")
        if r.get("ok") is not None:
            bits.append("下りた" if r["ok"] else "下りていない")
        if r.get("still_loaded") is not None:
            bits.append(f"載っているもの: {', '.join(r['still_loaded']) or 'なし'}")
        if r.get("mac"):
            bits.append(describe_mac(r["mac"]))
        if r.get("ollama"):
            bits.append(f"Ollama {r['ollama']}")
        out.append("  ".join(bits))
    turns = [r for r in rows if r["event"] == "turn"]
    if turns:
        firsts = sorted(r["first_text_seconds"] for r in turns if r.get("first_text_seconds") is not None)
        out.append(f"発言 {len(turns)} 回: 平均 {sum(r['seconds'] for r in turns) / len(turns):.1f} 秒"
                   + (f"、最初の文字まで 中央 {firsts[len(firsts) // 2]:.1f} 秒" if firsts else "")
                   + f"、差し戻しのあった発言 {sum(bool(r.get('rejected')) for r in turns)} 回")
    return "\n".join(out)

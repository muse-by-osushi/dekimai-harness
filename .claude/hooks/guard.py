#!/usr/bin/env python3
"""確かめ用の問題（eval/holdout/）と実機のフォルダに、Claude Code から触れないようにするフック。

実機のフォルダは、いま動いている ~/dekimai-live（コード）と ~/dekimai-data（メモ・手紙・記録）、戻すときのための ~/local-brother。

.claude/settings.json から 2 回呼ばれます。

- PreToolUse: 道具を使う前に、パスとコマンドの文を見て、触れるものなら止める。
- PostToolUse: 道具を使った後に、出力に確かめ用の問題の文面が混ざっていたら、Claude に渡る前に伏せる
  （``grep -r`` や、名前を書かずにファイルを開く Python のように、使う前には分からないものの受け皿）。

うっかりを止めるための仕組みで、わざと避けようとする相手を止める壁ではありません。残る抜け道は eval/README.md にあります。
持ち主がふつうのターミナルで回すコマンドには関係しません。標準ライブラリだけで動きます。
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

LIVE_NAMES = ("dekimai-live", "dekimai-data", "local-brother")
"""ホームにある実機のフォルダ。``-old`` のような続きの付いた控えも同じに扱う。"""
HELD_WHY = ("確かめ用の問題（eval/holdout/）は、改善の循環では読まず、変えず、回しません。"
            "回すのは持ち主です（ふつうのターミナルで）。検索なら eval/cases/ や dekimai/ のように場所を絞ってください。"
            "コミットの文などで触れたいだけなら「確かめ用」と書いてください。")
LIVE_WHY = ("実機のフォルダ（~/" + "、~/".join(LIVE_NAMES) + "）には触れません。必要なら持ち主に頼んでください。"
            "文書の中のフォルダ名を直すなら Edit を使い、検索やコミットの文では ~/ を付けずに名前だけを書いてください。")
GUARD_WHY = "確かめ用を閉じている印（CLAUDECODE）は外せません。確かめ用を回すのは持ち主です。"
REDACTED = ("［伏せました］この出力には確かめ用の問題（eval/holdout/）の文面が入っていました。"
            "検索や読み込みの場所を eval/cases/ や dekimai/ のように絞って、もう一度試してください。")

# ---------- 使う前: パスとコマンド ----------

_EXCLUDES = re.compile(
    r"(?:--exclude(?:-dir)?[= ]|--ignore(?:-dir)?[= ]|(?:-g|--i?glob)[= ]?!|(?:-not|!) -path |:!|:\^|:\(exclude\))"
    r"[^\s;|&<>]*holdout[^\s;|&<>]*")
"""「確かめ用を除いて探す」書き方。これは止めない。"""
_GLOB_CHARS = re.compile(r"[*?\[]")


def path_reason(raw: str, cwd: str) -> str | None:
    """このパスに触れてはいけない理由（触れてよければ None）。リンクをたどった先も見る。"""
    path = Path(os.path.expanduser(raw))
    path = path if path.is_absolute() else Path(cwd) / path
    for p in (os.path.normpath(path), os.path.realpath(path)):
        low = p.lower()  # macOS のファイル名は大文字と小文字を区別しない
        if "/eval/holdout" in low or re.search(r"/eval/results/[^/]*holdout", low):
            return HELD_WHY
        if any(f"/{name}" in low for name in LIVE_NAMES):
            return LIVE_WHY
    return None


_HOME_ITSELF = re.compile(
    r"(?:^|[\s=(,])(?:~|\$home|\$\{home\}|\.\.)/?(?=[\s;&|),]|$)|\bcd\s*(?=[;&|]|$)|\bhome\b(?!/)")
"""ホームそのもの（リポジトリの 1 つ上も）を指す書き方。``cd ~``、``find ~``、``os.environ[HOME]`` など。"""


def names_live(low: str, cwd: str) -> bool:
    """コマンドが実機のフォルダを指しているか。

    README や docs にもフォルダの名前が出てくるので、名前だけの検索（``grep dekimai-data docs``）は通し、
    パスとして書いたとき（``~/dekimai-data``、``../dekimai-data``）と、ホームから名前で指したときだけ止める。
    """
    if "local-brother" in low:
        return True
    home = os.path.expanduser("~").lower().rstrip("/")
    at_home = cwd.lower().rstrip("/") == home or bool(_HOME_ITSELF.search(low)) or bool(
        re.search(rf"{re.escape(home)}/?(?=[\s;&|),]|$)", low))
    beside_home = os.path.dirname(cwd.lower().rstrip("/")) == home
    for word in re.split(r"[\s;|&()<>=:,`]+", low):
        parts = word.split("/")
        for i, part in enumerate(parts):
            glob = _GLOB_CHARS.search(part)
            if not any(fnmatch.fnmatch(n, part) if glob else part.startswith(n) for n in LIVE_NAMES):
                continue
            before_it = "/".join(parts[:i])
            if i == 0:
                hit = at_home and not (glob and glob.start() < 3)
            elif glob:  # 途中に * や ? があるときは、ホームの直下を指すものだけ
                hit = before_it in ("~", "$home", "${home}", home) or (before_it == ".." and beside_home)
            else:
                hit = True
            if hit:
                return True
    return False


def command_reason(command: str, cwd: str = "/") -> str | None:
    """このコマンドを止める理由（流してよければ None）。"""
    text = re.sub(r"""\\\n|["'\\]""", "", command)  # 引用符や \ で名前を割った書き方を戻す
    text = _EXCLUDES.sub(" ", text)
    low = text.lower()
    if names_live(low, cwd):
        return LIVE_WHY
    if "claudecode" in low:
        return GUARD_WHY
    if "holdout" in low or re.search(r"--se?t?[= ]+all\b", low):
        return HELD_WHY
    # eval/h*/ のように、* や ? で指した場合
    for m in re.finditer(r"\beval/([^\s/;|&()]+)", low):
        if _GLOB_CHARS.search(m.group(1)) and fnmatch.fnmatch("holdout", m.group(1)):
            return HELD_WHY
    # cd した後の hold*/ のように、名前の頭だけ書いた場合
    for seg in re.split(r"[\s/;|&()=:]+", low):
        if _GLOB_CHARS.search(seg) and _GLOB_CHARS.search(seg).start() >= 3:
            if fnmatch.fnmatch("holdout", seg):
                return HELD_WHY
    return None


def before(event: dict[str, Any]) -> str | None:
    tool, args, cwd = event.get("tool_name", ""), event.get("tool_input") or {}, event.get("cwd") or os.getcwd()
    if isinstance(args.get("command"), str):  # Bash, Monitor
        reason = command_reason(args["command"], cwd)
        # eval/ や ~ に入ってから相対パスで指す場合
        return reason or path_reason(".", cwd)
    paths = [args.get(k) for k in ("file_path", "notebook_path", "path")]
    if tool in ("Glob", "Grep"):
        base = args.get("path") or cwd
        paths += [os.path.join(base, args[k]) for k in (("pattern",) if tool == "Glob" else ("glob",)) if args.get(k)]
    for p in paths:
        if isinstance(p, str) and (reason := path_reason(p, cwd)):
            return reason
    url = args.get("url")
    if isinstance(url, str) and "eval/holdout" in url.lower():
        return HELD_WHY
    return None


# ---------- 使った後: 出力に混ざった文面 ----------

SHINGLE = 14
"""この文字数だけ続けて同じなら、確かめ用の文面とみなす。"""

_JAPANESE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        value = list(value.values())
    return [s for v in value for s in _strings(v)] if isinstance(value, list) else []


def _pieces(text: str) -> set[str]:
    """SHINGLE 文字ずつの並び。日本語の少ない並び（id や TOOL の行の書き方）は、ほかにもあるので数えない。"""
    pieces = (text[i:i + SHINGLE] for i in range(len(text) - SHINGLE + 1))
    return {p for p in pieces if len(_JAPANESE.findall(p)) >= 6}


def _texts(directory: Path) -> list[str]:
    out: list[str] = []
    for p in sorted(directory.glob("*.json")):
        out += _strings(json.loads(p.read_text(encoding="utf-8")))
    return out


def fingerprints(repo: Path) -> set[str]:
    """確かめ用の問題だけに出てくる文字の並び。本番の問題（cases/）にもある並びは除く。"""
    held = {p for s in _texts(repo / "eval" / "holdout") for p in _pieces(s)}
    return held - {p for s in _texts(repo / "eval" / "cases") for p in _pieces(s)}


def leaks(text: str, marks: set[str]) -> bool:
    if "\\u" in text:  # JSON の \\u3042 の書き方も見る
        text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), text)
    return any(text[i:i + SHINGLE] in marks for i in range(len(text) - SHINGLE + 1))


def redact(value: Any, marks: set[str]) -> Any:
    """出力の形はそのままに、文面の入った文字列だけを差し替える。"""
    if isinstance(value, str):
        return REDACTED if leaks(value, marks) else value
    if isinstance(value, list):
        return [redact(v, marks) for v in value]
    if isinstance(value, dict):
        return {k: redact(v, marks) for k, v in value.items()}
    return value


def main() -> int:
    event = json.load(sys.stdin)
    name = event.get("hook_event_name")
    if name == "PreToolUse":
        reason = before(event)
        out = {"permissionDecision": "deny", "permissionDecisionReason": reason} if reason else None
    else:
        response = event.get("tool_response")
        repo = Path(__file__).resolve().parents[2]
        cleaned = redact(response, fingerprints(repo))
        out = {"updatedToolOutput": cleaned} if cleaned != response else None
    if out:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": name, **out}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as e:  # 読めない入力や壊れた問題のときは、通さずに止める（終了コード 2）
        print(f"guard.py が動かないので止めました: {type(e).__name__}: {e}", file=sys.stderr)
        raise SystemExit(2)

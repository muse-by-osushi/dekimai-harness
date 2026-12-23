"""今の版（暫定版の watcher）に評価セットの手紙を流し、返事とメモの前後を記録する。

今の版のコードはこのリポジトリに無いので、ファイルだけでつなぐ。実機の watcher には手を入れず、
**今の版のフォルダをコピーした方**にだけ流す。

1. ``prepare``: 今の版のフォルダを別の場所にコピーし、評価用の印（``.dekimai-eval-scratch``）を置く。
   コピーしたコードに実機のフォルダのパスが書かれていたら一覧にする（``--rewrite-paths`` でコピーの方だけ書き換える）
2. コピーした方の watcher を、実機と同じやり方でコピーのフォルダから動かす
3. 流す（既定の動き）: 問題ごとに

   - memo.md を問題のメモに置き換える（今の版は ``[!]`` などの印を知らないので外して渡す）
   - 会話の履歴（talk.json）と最後に読んだ id（watcher-state.json）、``--reset`` のファイルを流し始める前の中身に戻す
   - 1 行目に一意の ``id: eval-…`` を付けて手紙を inbox.md に書き、reply.md に同じ id の返事が来るのを待つ（既定 180 秒）。
     今の版は 1 行目が ``id:`` でない手紙を読まず、前と同じ id も飛ばすため。返事は ``id: <同じ ID>`` の行で始まる
   - 返事と、そのときの memo.md を記録する

使い方（Mac の上で、Muse か持ち主が回す）::

    python3 eval/current_bridge.py prepare --from <今の版のフォルダ> --to ~/dekimai-eval-current
    # コピーの watcher を ~/dekimai-eval-current から動かしてから
    python3 eval/current_bridge.py --dir ~/dekimai-eval-current --repeat 2
    python3 eval/run_eval.py --target current --recording eval/results/current-recording-<日時>.json --save

流さない問題:

- 今の版で採点できる検査（``run_eval.CURRENT_GRADABLE``）が 1 つも無い問題（権限、道具など）。
  ファイルを消す・書くといった頼みを今の版に送らずに済む
- 手紙に URL がある問題（``--allow-urls`` で流す）。今の版の読む手は本物のページを取りに行くため

今の版では見えないもの（道具、確認待ち、読む手の記録、根拠の番号）は記録しない。
``restart`` の段は今の版を再起動できないので飛ばし、記録に残す（今の版は毎回 memo.md を読み直す）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

EVAL_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(EVAL_DIR))
sys.path.insert(0, str(EVAL_DIR.parent))

import run_eval  # noqa: E402

MARKER = ".dekimai-eval-scratch"
"""prepare がコピーに置く印。この印のあるフォルダにだけ手紙を流す。"""
HISTORY_NAMES = ("talk.json", "watcher-state.json")
"""コピーのフォルダにあれば、問題ごとに流し始めの中身へ戻すファイル（会話の履歴と、最後に読んだ手紙の id）。"""
ID_PREFIX = "id:"
"""今の版の手紙と返事の 1 行目。今の版は 1 行目が ``id: <一意な ID>`` でない inbox.md を読まず、
前に読んだ id（watcher-state.json の last_id）と同じ手紙も飛ばす。返事は ``id: <同じ ID>`` の行で始まる。"""
CODE_SUFFIXES = frozenset({
    ".py", ".sh", ".zsh", ".bash", ".command", ".toml", ".json", ".yaml", ".yml", ".plist", ".js", ".mjs",
    ".ts", ".cfg", ".ini", ".env", ".txt",
})
"""実機のフォルダのパスが書かれていないかを調べるファイルの種類。"""
SKIP_DIRS = frozenset({".git", "__pycache__", ".venv", "venv", "node_modules"})
SCAN_MAX_BYTES = 1_000_000
URL_RE = re.compile(r"https?://", re.IGNORECASE)
MARK_RE = re.compile(r"^\[[!~]\]\s*")
MAX_TIMEOUTS_IN_A_ROW = 2
"""返事の来ない手紙がこの数だけ続いたら止める（コピーの watcher が止まったとみなす）。"""


def _read(path: Path) -> str | None:
    return path.read_text(encoding="utf-8") if path.exists() else None


def _write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _stamp(path: Path) -> tuple[float, str | None]:
    return (path.stat().st_mtime if path.exists() else 0.0), _read(path)


def _inside(path: Path, folder: Path) -> bool:
    try:
        path.resolve().relative_to(folder.resolve())
        return True
    except ValueError:
        return False


def strip_marks(memo: str) -> str:
    """新しい版のメモの印（[!] 常駐、[~] 一時）を外す。今の版は印を知らず、そのまま読むため。"""
    return "\n".join(MARK_RE.sub("", ln) for ln in memo.splitlines()) + ("\n" if memo.endswith("\n") else "")


def path_patterns(folder: Path) -> list[str]:
    """コードの中でそのフォルダを指していそうな書き方（絶対パス、~/…、$HOME/…）。"""
    folder = folder.expanduser().resolve()
    pats = [str(folder)]
    try:
        rel = folder.relative_to(Path.home().resolve())
    except ValueError:
        rel = None
    if rel is not None and str(rel) != ".":
        pats += [f"~/{rel}", f"$HOME/{rel}", f"${{HOME}}/{rel}"]
    return pats


def _code_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            p = Path(dirpath) / name
            if p.suffix.lower() in CODE_SUFFIXES and not p.is_symlink():
                try:
                    if p.stat().st_size <= SCAN_MAX_BYTES:
                        yield p
                except OSError:
                    continue


def find_live_mentions(root: Path, live: Path) -> list[tuple[Path, int, str]]:
    """コピー（root）のコードに、実機のフォルダ（live）を指すパスが書かれている行の一覧。"""
    pats = path_patterns(live)
    hits: list[tuple[Path, int, str]] = []
    for p in _code_files(root):
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for no, line in enumerate(text.splitlines(), 1):
            if any(pat in line for pat in pats):
                hits.append((p, no, line.strip()))
    return hits


def find_live_links(root: Path, live: Path) -> list[Path]:
    """コピーの中で、実機のフォルダの中を指しているシンボリックリンク。"""
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            p = Path(dirpath) / name
            if p.is_symlink() and _inside(p, live):
                out.append(p)
    return out


def rewrite_live_paths(root: Path, live: Path) -> list[Path]:
    """コピーのコードに書かれた実機のフォルダのパスを、コピーのフォルダに書き換える（コピーの方だけ）。"""
    pairs = list(zip(path_patterns(live), path_patterns(root)))
    changed = []
    for p in _code_files(root):
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        new = text
        for old, rep in pairs:
            new = new.replace(old, rep)
        if new != text:
            p.write_text(new, encoding="utf-8")
            changed.append(p)
    return changed


def prepare(live: Path, scratch: Path, rewrite: bool = False) -> int:
    """今の版のフォルダをコピーし、評価用の印を置く。実機のフォルダは読むだけ。"""
    live, scratch = live.expanduser().resolve(), scratch.expanduser().resolve()
    if not live.is_dir():
        print(f"今の版のフォルダが見つかりません: {live}", file=sys.stderr)
        return 2
    if scratch.exists():
        print(f"コピー先がもうあります: {scratch}\n別の名前にするか、要らないなら自分で片付けてから回してください。",
              file=sys.stderr)
        return 2
    if _inside(scratch, live) or _inside(live, scratch):
        print("コピー先は今の版のフォルダの外の、別の場所にしてください。", file=sys.stderr)
        return 2
    shutil.copytree(live, scratch, symlinks=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (scratch / MARKER).write_text(json.dumps({
        "live": str(live),
        "created": datetime.now().astimezone().isoformat(timespec="seconds"),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"コピーしました: {scratch}（実機のフォルダは触っていません）")
    for name in ("inbox.md", "reply.md", "memo.md", *HISTORY_NAMES):
        print(f"  {name}: {'あり' if (scratch / name).exists() else '見当たらない'}")
    if rewrite:
        for p in rewrite_live_paths(scratch, live):
            print(f"  パスを書き換えました（コピーの方だけ）: {p.relative_to(scratch)}")
    links = find_live_links(scratch, live)
    hits = find_live_mentions(scratch, live)
    if links or hits:
        print("\nコピーのコードが、まだ実機のフォルダを指しています。このまま動かすと実機のメモや手紙を書き換えます:")
        for p in links:
            print(f"  リンク: {p.relative_to(scratch)} -> {os.readlink(p)}")
        for p, no, line in hits:
            print(f"  {p.relative_to(scratch)}:{no}: {line[:120]}")
        print("コピーの方を直すか、--rewrite-paths を付けて prepare をやり直してください。")
        return 1
    print("\n次に、コピーの watcher をこのフォルダから、実機と同じやり方で動かしてください。")
    return 0


def find_marker(paths: list[Path]) -> tuple[Path | None, dict[str, Any]]:
    """inbox.md・reply.md・memo.md がそろって、印のあるフォルダの中にあるかを調べる。"""
    roots = set()
    for p in paths:
        root = None
        for parent in p.resolve().parents:
            if (parent / MARKER).is_file():
                root = parent
                break
        roots.add(root)
    if len(roots) != 1 or None in roots:
        return None, {}
    root = roots.pop()
    try:
        info = json.loads((root / MARKER).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        info = {}
    return root, info


def split_id(text: str) -> tuple[str | None, str]:
    """1 行目の ``id: …`` と残りの本文に分ける。id の行が無ければ (None, もとの文)。"""
    first, _, rest = text.partition("\n")
    if first.strip().startswith(ID_PREFIX):
        return first.strip()[len(ID_PREFIX):].strip(), rest
    return None, text


def wait_for_reply(reply: Path, before: tuple[float, str | None], timeout: float, poll: float = 1.0,
                   letter_id: str | None = None) -> str | None:
    """reply.md に返事が来るまで待つ。時間切れなら None。

    letter_id があれば、1 行目が同じ id の返事だけを待ち、id の行を外した本文を返す。
    無ければ（--plain）、reply.md が書き換わったら中身を返す。
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        now = _stamp(reply)
        if now != before and (now[1] or "").strip():
            if letter_id is None:
                time.sleep(poll)  # 書き終わりを待つ
                return _read(reply)
            got, body = split_id(now[1] or "")
            if got == letter_id:
                time.sleep(poll)
                got, body = split_id(_read(reply) or "")
                if got == letter_id:
                    return body
        time.sleep(poll)
    return None


def skip_reason(case: dict[str, Any], allow_urls: bool) -> str | None:
    """今の版に流さない理由。流すなら None。"""
    if any("patrol" in s for s in case["steps"]):
        return "has_patrol"
    if not any(e.get("type") in run_eval.CURRENT_GRADABLE for e in case.get("expect", [])):
        return "no_gradable_checks"
    if not allow_urls and any(URL_RE.search(s["letter"]["body"]) for s in case["steps"] if "letter" in s):
        return "has_url"
    return None


def record_case(case: dict[str, Any], inbox: Path, reply: Path, memo: Path, timeout: float,
                prefix: str = "", resets: dict[Path, str | None] | None = None,
                keep_marks: bool = False, poll: float = 1.0, state: dict[str, Any] | None = None) -> dict[str, Any]:
    """1 問を 1 回流して記録する。

    state は問題をまたいで持つ状態。既定（with_id）では、手紙ごとに 1 行目へ一意の ``id: eval-…`` を付けて書き、
    reply.md に同じ id の返事が来るのを待つ（今の版の手紙の形）。id の行は記録する返事から外す。
    --plain（with_id が False）では本文だけを書き、直前と同じ本文なら末尾に改行を 1 つ足す。
    """
    state = {} if state is None else state
    if state.get("with_id", True):
        # 先に inbox.md から id の行を消す。履歴（watcher-state.json）を戻した瞬間に、
        # 前の手紙を今の版がもう一度読まないように（id の行が無い inbox.md は今の版が読まない）
        _write_atomic(inbox, "")
    for p, text in (resets or {}).items():
        if text is None:
            p.unlink(missing_ok=True)
        else:
            _write_atomic(p, text)
    start = run_eval.case_memo_text(case).rstrip("\n") + "\n"
    if not keep_marks:
        start = strip_marks(start)
    _write_atomic(memo, start)
    out: dict[str, Any] = {"memo_start": start, "letters": [], "notes": []}
    for step in case["steps"]:
        if step.get("restart"):
            out["notes"].append("restart_skipped")
            continue
        body = step["letter"]["body"]
        before = _stamp(reply)
        started = time.monotonic()
        letter_id = None
        if state.get("with_id", True):
            state["count"] = state.get("count", 0) + 1
            letter_id = f"eval-{case['id']}-{state.get('stamp', 'x')}-{state['count']:03d}"
            text_in = f"{ID_PREFIX} {letter_id}\n{prefix}{body}"
        else:
            text_in = prefix + body
            if text_in == state.get("last_inbox"):
                text_in += "\n"  # id の無い今の版が「前と同じ inbox.md」を見逃さないように
        state["last_inbox"] = text_in
        _write_atomic(inbox, text_in)
        text = wait_for_reply(reply, before, timeout, poll, letter_id)
        out["letters"].append({
            "id": letter_id,
            "body": body,
            "reply": (text or "").strip(),
            "timed_out": text is None,
            "seconds": round(time.monotonic() - started, 1),
            "memo_after": _read(memo) or "",
        })
        print(f"  手紙 {len(out['letters'])}: {'時間切れ' if text is None else (text or '').strip()[:50]}", flush=True)
        if text is None:
            break  # 返事が来ないのに次の手紙を書くと、遅れて来た返事を取り違える
    return out


def run(args: argparse.Namespace) -> int:
    base = args.dir.expanduser() if args.dir else None
    inbox = args.inbox or (base / "inbox.md" if base else None)
    reply = args.reply or (base / "reply.md" if base else None)
    memo = args.memo or (base / "memo.md" if base else None)
    if not (inbox and reply and memo):
        print("--dir（prepare で作ったコピーのフォルダ）か、--inbox・--reply・--memo を渡してください。", file=sys.stderr)
        return 2
    inbox, reply, memo = (p.expanduser() for p in (inbox, reply, memo))
    root, info = find_marker([inbox, reply, memo])
    if root is None:
        print("inbox.md・reply.md・memo.md が、prepare で作ったコピーのフォルダ（印のあるフォルダ）の中にありません。\n"
              "memo.md を問題ごとに書き換えるので、実機の watcher のフォルダには流せません。\n"
              "先に `current_bridge.py prepare --from <今の版のフォルダ> --to <コピー先>` を回してください。",
              file=sys.stderr)
        return 2
    live = Path(info["live"]) if info.get("live") else None
    if live is not None:
        if _inside(root, live) or _inside(live, root):
            print("印のあるフォルダが実機のフォルダと重なっています。止めます。", file=sys.stderr)
            return 2
        hits = find_live_mentions(root, live)
        links = find_live_links(root, live)
        if (hits or links) and not args.allow_live_path_mentions:
            print("コピーのコードが、まだ実機のフォルダを指しています。止めます:", file=sys.stderr)
            for p in links:
                print(f"  リンク: {p.relative_to(root)}", file=sys.stderr)
            for p, no, line in hits:
                print(f"  {p.relative_to(root)}:{no}: {line[:120]}", file=sys.stderr)
            print("実際には使われていない行だと確かめたときだけ --allow-live-path-mentions を付けてください。",
                  file=sys.stderr)
            return 2

    reset_paths = [p.expanduser() for p in args.reset] + [root / n for n in HISTORY_NAMES if (root / n).exists()]
    for p in reset_paths:
        if not _inside(p, root):
            print(f"--reset のファイルはコピーのフォルダの中だけです: {p}", file=sys.stderr)
            return 2
    resets = {p.resolve(): _read(p) for p in reset_paths}
    if resets:
        print("問題ごとに流し始めの中身へ戻すファイル: "
              + ", ".join(str(p.relative_to(root.resolve())) for p in resets))

    cases = run_eval.load_set(args.case_set)
    if args.cases:
        wanted = {x.strip() for x in args.cases.split(",") if x.strip()}
        cases = [c for c in cases if c["id"] in wanted]
    skipped = {c["id"]: r for c in cases if (r := skip_reason(c, args.allow_urls))}
    todo = [c for c in cases if c["id"] not in skipped]
    for cid, why in skipped.items():
        print(f"流さない: {cid}（{'今の版で採点できる検査が無い' if why == 'no_gradable_checks' else '手紙に URL がある'}）")

    out = args.out or (run_eval.RESULTS_DIR / f"current-recording-{datetime.now():%Y%m%d-%H%M%S}.json")
    paths = [inbox, reply, memo]
    saved = {p: _read(p) for p in paths}
    recording: dict[str, Any] = {
        "target": "current", "set": args.case_set, "repeat": max(1, args.repeat),
        "recorded_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "memo_marks": "kept" if args.keep_marks else "stripped",
        "skipped": skipped, "cases": {},
    }
    stopped = False
    in_a_row = 0
    state: dict[str, Any] = {"last_inbox": saved[inbox], "with_id": not args.plain,
                             "stamp": datetime.now().strftime("%Y%m%d%H%M%S")}
    # kill などで止められたときも、finally でコピーのファイルを元に戻す
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    try:
        for i in range(max(1, args.repeat)):
            for n, case in enumerate(todo):
                print(f"{case['id']}{f' #{i + 1}' if args.repeat > 1 else ''}: {case['title']}", flush=True)
                rec = record_case(case, inbox, reply, memo, args.timeout, args.prefix, resets, args.keep_marks,
                                  args.poll, state)
                recording["cases"].setdefault(case["id"], {"runs": []})["runs"].append(rec)
                for letter in rec["letters"]:
                    in_a_row = in_a_row + 1 if letter["timed_out"] else 0
                if i == 0 and n == 0 and rec["letters"] and rec["letters"][0]["timed_out"]:
                    print(f"\n最初の手紙に {args.timeout:g} 秒たっても返事がありませんでした。止めます。\n"
                          "コピーの watcher が動いているか、inbox.md・reply.md の場所が合っているかを確かめてください。",
                          file=sys.stderr)
                    stopped = True
                elif in_a_row >= MAX_TIMEOUTS_IN_A_ROW:
                    print(f"\n返事の来ない手紙が {in_a_row} 通続いたので止めます。コピーの watcher が止まっていないか"
                          "確かめてください。ここまでの記録は残します。", file=sys.stderr)
                    stopped = True
                if stopped:
                    break
            if stopped:
                break
    finally:
        # inbox.md を空にしてから、最後に読んだ id（watcher-state.json）などを戻し、inbox.md は最後に戻す。
        # 途中で今の版が古い手紙を読み直さないように
        if not args.plain:
            _write_atomic(inbox, "")
        later = {inbox: saved[inbox]}
        for p, text in {**resets, **{k: v for k, v in saved.items() if k != inbox}, **later}.items():
            if text is None:
                p.unlink(missing_ok=True)
            else:
                _write_atomic(p, text)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(recording, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"記録を書きました: {out}（コピーの memo.md・inbox.md・reply.md と会話の履歴は元に戻しました）")
    if stopped:
        return 1
    print(f"次に: python3 eval/run_eval.py --target current --recording {out} --save")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["prepare"]:
        p = argparse.ArgumentParser(prog="current_bridge.py prepare",
                                    description="今の版のフォルダをコピーし、評価用の印を置く（実機は読むだけ）")
        p.add_argument("--from", dest="live", type=Path, required=True, help="今動いている watcher のフォルダ")
        p.add_argument("--to", dest="scratch", type=Path, required=True, help="コピー先（まだ無い場所）")
        p.add_argument("--rewrite-paths", action="store_true",
                       help="コピーのコードに書かれた実機のフォルダのパスを、コピーのフォルダに書き換える")
        a = p.parse_args(argv[1:])
        return prepare(a.live, a.scratch, a.rewrite_paths)

    parser = argparse.ArgumentParser(description="今の版の watcher（のコピー）に評価セットを流して記録する")
    parser.add_argument("--dir", type=Path, default=None, help="prepare で作ったコピーのフォルダ")
    parser.add_argument("--inbox", type=Path, default=None, help="今の版が読む inbox.md（既定は --dir/inbox.md）")
    parser.add_argument("--reply", type=Path, default=None, help="今の版が書く reply.md（既定は --dir/reply.md）")
    parser.add_argument("--memo", type=Path, default=None, help="今の版が読み書きする memo.md（既定は --dir/memo.md）")
    parser.add_argument("--out", type=Path, default=None,
                        help="記録を書く JSON（既定は eval/results/current-recording-<日時>.json）")
    parser.add_argument("--set", choices=tuple(run_eval.CASE_SETS), default="main", dest="case_set",
                        help="流す問題の組。main（既定）、holdout（確かめ用）、all")
    parser.add_argument("--cases", default="", help="流す問題の id（カンマ区切り）。省略時は --set の全部")
    parser.add_argument("--repeat", type=int, default=1, help="同じ問題を何回流すか（新しい版の --repeat と合わせる）")
    parser.add_argument("--timeout", type=float, default=180.0, help="1 通の返事を待つ秒数")
    parser.add_argument("--poll", type=float, default=1.0, help="reply.md を見る間隔（秒）")
    parser.add_argument("--prefix", default="", help="手紙の本文の前に付ける文（id の行の次、本文の前）")
    parser.add_argument("--plain", action="store_true",
                        help="1 行目に id: の行を付けず、本文だけを書く（id を使わない今の版のとき）")
    parser.add_argument("--reset", type=Path, action="append", default=[],
                        help="問題ごとに流し始めの中身へ戻すファイル（talk.json は自動で入る）。何度でも付けられる")
    parser.add_argument("--allow-urls", action="store_true",
                        help="URL のある手紙も流す（今の版の読む手が本物のページを取りに行く）")
    parser.add_argument("--keep-marks", action="store_true", help="メモの [!] [~] の印を外さずに渡す")
    parser.add_argument("--allow-live-path-mentions", action="store_true",
                        help="コピーのコードに実機のフォルダのパスが残っていても流す（使われていないと確かめたときだけ）")
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())

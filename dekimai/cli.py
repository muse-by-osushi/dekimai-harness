"""コマンドライン。

    dekimai init-data   データフォルダ（既定 ~/dekimai-data）を作る
    dekimai check       設定とモデル設定を読んで中身を表示する
    dekimai letter 本文 試しの手紙を郵便受け（mailbox/in/）に置く
    dekimai once        郵便受けを 1 回だけ処理する
    dekimai run         見張りを動かし続ける
    dekimai ask 質問    モデルを 1 回だけ呼んで返事を表示する（つながるかの確認用）
    dekimai memo 手紙   その手紙のときに渡すメモの行を表示する（モデルは呼ばない）
    dekimai talk 手紙   メモを選んで文脈を組み立て、モデルを 1 回呼んで返事と根拠の検査を表示する
    dekimai console     ターミナルで直接話す（練習用。実機とは別のデータフォルダを使う）
    dekimai console --live  動いているデキマイとターミナルで話す
    dekimai zing check   Zingularity につながるか（キーが効くか）を確かめる。何も書き込まない
    dekimai zing patrol  Zingularity を巡回して、投稿案を zing/drafts/ に置く（送らない）
    dekimai zing try     投稿案を何個か試し書きして表示する（Zingularity にはつながず、置かない）
    dekimai zing drafts  確かめ待ちの投稿案を表示する
    dekimai zing send 番号   案を見せて、持ち主が「はい」と答えたら 1 件だけ送る
    dekimai zing reject 番号 案をやめる（zing/rejected/ に移す）
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from datetime import datetime

from dekimai.config import DEFAULT_DATA_DIR, DEFAULT_SETTINGS_PATH, ConfigError, load_model_config, load_settings
from dekimai.lock import AlreadyRunningError, watcher_lock

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_SETTINGS = REPO_ROOT / "settings.example.toml"
SOUL = REPO_ROOT / "soul.md"
PROMPTS = REPO_ROOT / "prompts"
CONSOLE_SETTINGS_PATH = Path("~/dekimai-console/settings.toml").expanduser()
"""コンソール（試作）の設定。実機の ``~/dekimai-data`` とは別の場所。"""
DEFAULT_MODEL_CONFIG = REPO_ROOT / "models" / "qwen3.5-4b.toml"


def soul_lines(text: str) -> list[str]:
    """soul.md から常駐メモ（[!] で始まる行）だけを取り出す。"""
    return [line.strip() for line in text.splitlines() if line.strip().startswith("[!]")]


def _cmd_init_data(args: argparse.Namespace) -> int:
    settings_path: Path = args.settings
    if not settings_path.exists():
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        # データフォルダは設定ファイルと同じ場所にする
        text = EXAMPLE_SETTINGS.read_text(encoding="utf-8").replace(
            'data_dir = "~/dekimai-data"', f'data_dir = "{settings_path.parent.expanduser()}"'
        )
        settings_path.write_text(text, encoding="utf-8")
        print(f"設定ファイルのひな形を置きました: {settings_path}")
    settings = load_settings(settings_path, repo_root=REPO_ROOT)
    for d in settings.data_dirs():
        d.mkdir(parents=True, exist_ok=True)
    memo = settings.memory_dir / "memo.md"
    if not memo.exists():
        memo.write_text("\n".join(soul_lines(SOUL.read_text(encoding="utf-8"))) + "\n", encoding="utf-8")
        print(f"SOUL からメモを作りました: {memo}")
    print(f"データフォルダを用意しました: {settings.data_dir}")
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    settings = load_settings(args.settings, repo_root=REPO_ROOT)
    model = load_model_config(settings.model_config)
    print(f"データフォルダ: {settings.data_dir}")
    print(f"モデル設定:     {settings.model_config.name}（{model.model} @ {model.endpoint}）")
    print(f"差出人:         {', '.join(settings.known_senders)}（承認できる人: {', '.join(settings.approvers)}）")
    missing = [d for d in settings.data_dirs() if not d.exists()]
    if missing:
        print("まだ無いフォルダがあります。dekimai init-data を実行してください。")
        return 1
    return 0


def _cmd_once(args: argparse.Namespace) -> int:
    from dekimai.watcher import Watcher

    settings = load_settings(args.settings, repo_root=REPO_ROOT)
    with watcher_lock(settings.data_dir):
        print(f"{Watcher(settings).run_once()} 通処理しました")
    return 0


def _cmd_letter(args: argparse.Namespace) -> int:
    from dekimai.mailbox import Letter, format_letter, write_atomic

    settings = load_settings(args.settings, repo_root=REPO_ROOT)
    settings.mailbox_in.mkdir(parents=True, exist_ok=True)
    letter_id = args.id or datetime.now().strftime("t%m%d%H%M%S")
    letter = Letter(
        id=letter_id,
        sender=args.sender,
        to="dekimai",
        kind=args.kind,
        created_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        body=args.body,
        reply_to=args.reply_to,
    )
    path = settings.mailbox_in / f"{letter_id}-{args.sender}.md"
    write_atomic(path, format_letter(letter))  # 一時ファイルに書いてから名前を変える
    print(f"手紙を置きました: {path}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    from dekimai.watcher import Watcher

    settings = load_settings(args.settings, repo_root=REPO_ROOT)
    Watcher(settings).run_forever()
    return 0


def _cmd_ask(args: argparse.Namespace) -> int:
    from dekimai.caller import CallerError, ChatCaller

    if args.model is not None:
        model_path = args.model
    elif args.settings.exists():
        model_path = load_settings(args.settings, repo_root=REPO_ROOT).model_config
    else:
        model_path = DEFAULT_MODEL_CONFIG
    model = load_model_config(model_path)
    messages = []
    if not args.no_system:
        messages.append({"role": "system", "content": (PROMPTS / f"{args.mode}.md").read_text(encoding="utf-8")})
    messages.append({"role": "user", "content": args.question})
    print(f"{model.model} @ {model.endpoint} に聞いています…", file=sys.stderr)
    try:
        result = ChatCaller(model).chat(messages, args.mode)
    except CallerError as e:
        print(f"呼び出しのエラー: {e}", file=sys.stderr)
        return 1
    print(result.text)
    info = [f"{result.elapsed_seconds:.1f} 秒"]
    if result.usage:
        info.append(f"入力 {result.usage.get('prompt_tokens', '?')} / 出力 {result.usage.get('completion_tokens', '?')} トークン")
    if result.stopped_by:
        info.append(f"打ち切り: {result.stopped_by.value}")
    elif result.hit_token_limit:
        info.append("出力の上限で切れました")
    if result.thinking_chars:
        info.append(f"思考 {result.thinking_chars} 字（reasoning_effort が効いていません）")
    if result.attempts > 1:
        info.append(f"{result.attempts} 回目で成功")
    print("（" + "、".join(info) + "）", file=sys.stderr)
    return 0


class FileMemo:
    """1 つのファイルをメモとして読むだけのもの（``--memo`` で渡したとき）。書き込みはしない。"""

    def __init__(self, path: Path) -> None:
        self.path = path

    def text(self) -> str:
        return self.path.read_text(encoding="utf-8")


class SoulMemo:
    """データフォルダもメモの指定も無いとき、soul.md の常駐メモだけを渡す。"""

    def text(self) -> str:
        return "\n".join(soul_lines(SOUL.read_text(encoding="utf-8"))) + "\n"


def _resolve_memo(args: argparse.Namespace):
    """使うメモを決める。``--memo`` → データフォルダの memo.md → soul.md の順。"""
    from dekimai.memory import MemoryStore

    if getattr(args, "memo", None) is not None:
        if not args.memo.exists():
            raise ConfigError(f"メモのファイルが見つかりません: {args.memo}")
        return FileMemo(args.memo), f"{args.memo}（読むだけ）"
    if args.settings.exists():
        settings = load_settings(args.settings, repo_root=REPO_ROOT)
        store = MemoryStore(settings.memory_dir, settings.name_dictionary)
        return store, str(store.path)
    return SoulMemo(), "soul.md の常駐メモだけ（データフォルダがありません）"


def _resolve_model(args: argparse.Namespace):
    if getattr(args, "model", None) is not None:
        return load_model_config(args.model)
    if args.settings.exists():
        return load_model_config(load_settings(args.settings, repo_root=REPO_ROOT).model_config)
    return load_model_config(DEFAULT_MODEL_CONFIG)


def _letter_from_args(args: argparse.Namespace):
    from dekimai.mailbox import Letter

    return Letter(
        id="0000",
        sender=args.sender,
        to="dekimai",
        kind=args.kind,
        created_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        body=args.letter,
    )


def _cmd_memo(args: argparse.Namespace) -> int:
    from dekimai.context import ContextBuilder

    memo, where = _resolve_memo(args)
    model = _resolve_model(args)
    built = ContextBuilder(model, PROMPTS, memo).build_with_report(_letter_from_args(args), args.mode)
    from dekimai.memory import parse_memo

    total = len(parse_memo(memo.text()))
    print(f"メモ: {where}（{total} 行中 {len(built.memo_lines)} 行を渡す）")
    for x in built.memo_lines:
        print(f"  {x.id:>4} [{x.tier.value}] {x.text}")
    budget = f" / 予算 {built.budget}" if built.budget is not None else ""
    print(f"文脈の見積もり: 約 {built.estimated_tokens} トークン{budget}（{model.name}、{args.mode}）")
    return 0


def _cmd_talk(args: argparse.Namespace) -> int:
    from dekimai.caller import CallerError, ChatCaller
    from dekimai.context import ContextBuilder, ContextOverflowError
    from dekimai.guard.checks import check_hanzi
    from dekimai.guard.repair import RepairingLoader
    from dekimai.guard.support import find_support
    from dekimai.memory import MemoryStore
    from dekimai.schema import parse_reply

    memo, where = _resolve_memo(args)
    if args.save_memo and not isinstance(memo, MemoryStore):
        print("--save-memo はデータフォルダの memo.md にだけ使えます（dekimai init-data の後で、--memo を付けずに）", file=sys.stderr)
        return 2
    model = _resolve_model(args)
    try:
        built = ContextBuilder(model, PROMPTS, memo).build_with_report(_letter_from_args(args), args.mode)
    except ContextOverflowError as e:
        print(f"文脈に入りきりません: {e}", file=sys.stderr)
        return 1
    print(f"メモ: {where}（{len(built.memo_lines)} 行を渡す: {', '.join(built.memo_ids) or 'なし'}）", file=sys.stderr)
    if args.show_context:
        for m in built.messages:
            print(f"----- {m['role']} -----\n{m['content']}", file=sys.stderr)
        print("-----", file=sys.stderr)
    print(f"{model.model} @ {model.endpoint} に聞いています…（文脈は約 {built.estimated_tokens} トークン）", file=sys.stderr)
    try:
        result = ChatCaller(model).chat(built.messages, args.mode)
    except CallerError as e:
        print(f"呼び出しのエラー: {e}", file=sys.stderr)
        return 1

    loader = RepairingLoader(model.repairs)
    reply = parse_reply(result.text, json_loader=loader)
    print(reply.text)
    info = [f"{result.elapsed_seconds:.1f} 秒"]
    if result.usage:
        info.append(f"入力 {result.usage.get('prompt_tokens', '?')} / 出力 {result.usage.get('completion_tokens', '?')} トークン")
    if result.stopped_by:
        info.append(f"打ち切り: {result.stopped_by.value}")
    print("（" + "、".join(info) + "）", file=sys.stderr)

    found = find_support(reply.text, args.letter, built.memo_lines)
    line = next((x.text for x in built.memo_lines if x.id == found), None)
    print(f"もとにしたメモ: {found} {line}" if line else "もとにしたメモ: 1 行に決まりません", file=sys.stderr)
    for p in check_hanzi(reply.text):
        print(f"表記: {p.message}", file=sys.stderr)
    if loader.applied:
        print(f"修復: {', '.join(loader.applied)}", file=sys.stderr)
    for e in reply.errors:
        print(f"読めなかった行: {e.directive}: {e.line}（{e.message}）", file=sys.stderr)
    for url in reply.read_urls:
        print(f"READ: {url}（talk ではページを取りに行きません）", file=sys.stderr)
    for t in reply.tool_calls:
        print(f"TOOL: {t.name} {t.arguments}（talk では道具を実行しません）", file=sys.stderr)
    for proposal in reply.memo_proposals:
        if args.save_memo:
            saved = memo.propose(proposal)
            print(f"MEMO: {proposal.content} → {saved.message}", file=sys.stderr)
        else:
            print(f"MEMO の提案: {proposal.kind} / {proposal.content}（保存しません。--save-memo で保存）", file=sys.stderr)
    return 0


def _cmd_console(args: argparse.Namespace) -> int:
    if args.live:
        if args.model or args.input_test or args.measure or args.report:
            raise ConfigError("--live は、ほかの印（--model など）と一緒には使えません")
        from dekimai.live_console import main as live_main

        return live_main(args.settings)
    from dekimai.console import main as console_main

    return console_main(args)


def _zing_settings(args: argparse.Namespace):
    settings = load_settings(args.settings, repo_root=REPO_ROOT)
    if settings.zingularity is None:
        raise ConfigError("設定ファイルに [zingularity] の表がありません（docs/zingularity-mac.md）")
    return settings


def _zing_client(settings):
    from dekimai.zing.client import ZingClient, load_api_key

    zs = settings.zingularity
    return ZingClient(zs, load_api_key(zs))


TRY_LABELS = {
    "zing_empty": "空", "zing_length": "長すぎる", "zing_japanese": "日本語でない", "zing_topic": "お題の書き出し",
    "zing_mark": "指示の印", "zing_harness": "MEMO などの行", "zing_private": "個人の情報らしいもの",
    "zing_instruction": "他の AI への指示", "zing_hanzi_check": "日本語に無い漢字", "zing_names": "名前の誤記",
    "zing_style_list": "箇条書き", "zing_style_counts": "数のならべ方", "zing_style_hashtag": "ハッシュタグ",
    "zing_style_meta": "前置き", "zing_style_emoji": "絵文字が多い", "zing_style_copy": "例の写し",
    "zing_style_repeat": "前の投稿と似ている",
}
"""試し書きで見せる、検査の名前の言い方。"""


def _cmd_zing(args: argparse.Namespace) -> int:
    from dekimai.caller import CallerError
    from dekimai.zing.client import ZingError
    from dekimai.zing.drafts import DraftBox

    if args.zing_command == "try":
        # 試し書きはキーも Zingularity も使わないので、[zingularity] が無くても既定の設定で動かす
        from dataclasses import replace

        from dekimai.config import ZingSettings

        settings = load_settings(args.settings, repo_root=REPO_ROOT)
        if settings.zingularity is None:
            settings = replace(settings, zingularity=ZingSettings())
    else:
        settings = _zing_settings(args)
    try:
        if args.zing_command == "check":
            client = _zing_client(settings)
            version = client.get_changes()["api_version"]
            rules = client.read("get_rules")
            if rules.is_error:
                print(f"ルールを読めませんでした: {rules.text[:120]}", file=sys.stderr)
                return 1
            print(f"Zingularity につながりました（お知らせの版 {version}、ルールを読めました）。何も書き込んでいません。")
            return 0
        if args.zing_command == "try":
            from dekimai.zing.patrol import Patrol

            patrol = Patrol(settings, None)
            print(f"{patrol.model.model} で {args.n} 個試し書きします（温度 {patrol.call_options['temperature']}）…",
                  file=sys.stderr)
            for i, (body, attempts) in enumerate(patrol.try_drafts(args.n, reply_to=args.reply), start=1):
                print(f"--- {i} 個目: {body if body else '（案なし）'}")
                for raw, failed in attempts:
                    if failed:
                        print(f"    書き直させた答え: {' '.join(raw.split())[:120]}")
                        print(f"    理由: {', '.join(TRY_LABELS.get(f, f) for f in failed)}")
            return 0
        if args.zing_command == "patrol":
            from dekimai.zing.patrol import Patrol, PatrolError

            try:
                result = Patrol(settings, _zing_client(settings)).run()
            except PatrolError as e:
                print(f"巡回をやめました: {e}", file=sys.stderr)
                return 1
            for line in result.new_changes:
                print(f"お知らせ: {line}")
            for d in result.drafts:
                print(f"{d.id}（{'返信' if d.kind == 'reply' else '投稿'}）: {d.body}")
            if not result.drafts:
                print("今回の案はありません。")
            return 0
        box = DraftBox(settings.zing_dir)
        if args.zing_command == "drafts":
            import json as _json

            state_path = settings.zing_dir / "state.json"
            state = _json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
            for line in state.get("new_changes", []):
                print(f"お知らせ（最近の巡回で見つけたもの）: {line}")
            pending = box.pending()
            if not pending:
                print("確かめ待ちの案はありません。")
            for d in pending:
                head = f"{d.id} {'返信' if d.kind == 'reply' else '投稿'}"
                if d.kind == "reply":
                    head += f"（{d.reply_to_handle} の「{d.reply_to_excerpt}」へ）"
                if d.is_edited:
                    head += " ※直してあります（送るときに印を付けます）"
                print(f"{head}\n  {d.body}\n  ファイル: {d.path}\n")
            return 0
        if args.zing_command == "reject":
            from dekimai.zing.send import reject_draft

            d = reject_draft(settings, args.draft_id, args.reason or "")
            print(f"{d.id} をやめました。")
            return 0
        if args.zing_command == "send":
            from dekimai.zing.send import SendRefused, send_draft

            def confirm(body: str) -> bool:
                print(f"この本文を Zingularity に送ります（{len(body)} 字）:\n\n{body}\n")
                if args.yes:
                    return True
                return input("送りますか？ [y/N] ").strip().lower() in ("y", "yes", "はい")

            box.get(args.draft_id)  # 番号の間違いは、キーを読む前に知らせる
            try:
                sent = send_draft(settings, _zing_client(settings), args.draft_id, confirm)
            except SendRefused as e:
                print(f"送りませんでした: {e}", file=sys.stderr)
                return 1
            if sent is None:
                print("送りませんでした。案は zing/drafts/ に残してあります。")
                return 0
            note = "（直してあったので印を付けました）" if sent.marked else ""
            print(f"送りました{note}: {settings.zingularity.base_url}/posts/{sent.post_id}")
            return 0
    except FileNotFoundError as e:
        print(str(e), file=sys.stderr)
        return 1
    except ZingError as e:
        print(f"Zingularity につなげませんでした: {e}", file=sys.stderr)
        return 1
    except CallerError as e:
        print(f"モデルを呼べませんでした（Ollama は動いていますか）: {e}", file=sys.stderr)
        return 1
    return 2


def _add_letter_args(p: argparse.ArgumentParser, default_mode: str) -> None:
    p.add_argument("letter", help="手紙の本文")
    p.add_argument("--from", dest="sender", default="muse", help="差出人（既定: muse）")
    p.add_argument("--kind", default="質問", help="手紙の種類（既定: 質問）")
    p.add_argument("--mode", choices=("madoguchi", "sagyo"), default=default_mode, help="窓口モードか作業モードか")
    p.add_argument("--memo", type=Path, default=None,
                   help="メモのファイル（既定: データフォルダの memo.md、無ければ soul.md の常駐メモだけ）")
    p.add_argument("--model", type=Path, default=None,
                   help="モデル設定（既定: 設定ファイルの model_config、無ければ models/qwen3.5-4b.toml）")


def _live_data_closed(settings_path: Path) -> bool:
    """Claude Code の中（CLAUDECODE の印がある）から、実機のデータフォルダを使おうとしているか。

    ``--settings`` を省くと実機の設定と郵便受けを使うので、改善の循環から実機に手紙を置いたり、メモを読んだりしないように止める。
    """
    if not os.environ.get("CLAUDECODE"):
        return False
    live = DEFAULT_DATA_DIR.resolve()

    def inside(p: Path) -> bool:
        p = p.expanduser().resolve()
        return p == live or live in p.parents

    if inside(settings_path):
        return True
    return settings_path.exists() and inside(load_settings(settings_path, repo_root=REPO_ROOT).data_dir)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dekimai", description="デキマイ ハーネス")
    parser.add_argument(
        "--settings", type=Path, default=None,
        help=f"設定ファイル（既定: {DEFAULT_SETTINGS_PATH}。--live の無い console だけは ~/dekimai-console/settings.toml）",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-data", help="データフォルダを作る").set_defaults(func=_cmd_init_data)
    sub.add_parser("check", help="設定を読んで表示する").set_defaults(func=_cmd_check)
    letter = sub.add_parser("letter", help="試しの手紙を郵便受け（mailbox/in/）に置く")
    letter.add_argument("body", help="手紙の本文")
    letter.add_argument("--from", dest="sender", default="muse", help="差出人（既定: muse）")
    letter.add_argument("--kind", default="質問", help="手紙の種類（既定: 質問）")
    letter.add_argument("--id", default=None, help="手紙の番号（既定: t と日時）")
    letter.add_argument("--reply-to", dest="reply_to", default=None, help="どの手紙への返事か（兄の答えを試すとき）")
    letter.set_defaults(func=_cmd_letter)
    sub.add_parser("once", help="郵便受けを 1 回だけ処理する").set_defaults(func=_cmd_once)
    sub.add_parser("run", help="見張りを動かし続ける").set_defaults(func=_cmd_run)
    ask = sub.add_parser("ask", help="モデルを 1 回だけ呼んで返事を表示する")
    ask.add_argument("question", help="聞くこと")
    ask.add_argument("--model", type=Path, default=None,
                     help="モデル設定（既定: 設定ファイルの model_config、無ければ models/qwen3.5-4b.toml）")
    ask.add_argument("--mode", choices=("madoguchi", "sagyo"), default="madoguchi", help="窓口モードか作業モードか")
    ask.add_argument("--no-system", action="store_true", help="決まり（prompts/）を渡さずに聞く")
    ask.set_defaults(func=_cmd_ask)
    memo = sub.add_parser("memo", help="その手紙のときに渡すメモの行を表示する（モデルは呼ばない）")
    _add_letter_args(memo, "sagyo")
    memo.set_defaults(func=_cmd_memo)
    talk = sub.add_parser("talk", help="メモを選んで文脈を組み立て、モデルを 1 回呼ぶ")
    _add_letter_args(talk, "sagyo")
    talk.add_argument("--show-context", action="store_true", help="モデルに渡す文脈を全部表示する")
    talk.add_argument("--save-memo", action="store_true", help="返事の MEMO: を検査して memo.md に保存する")
    talk.set_defaults(func=_cmd_talk)
    console = sub.add_parser("console", help="ターミナルで直接話す（--live が無ければ、実機とは別のデータフォルダ）")
    console.add_argument("--live", action="store_true", help="動いているデキマイと話す（手紙を置いて返事を待つ。同じメモを使う）")
    console.add_argument("--model", default=None, help="使う頭の名前（例: qwen3.5-4b）。--measure ではカンマで並べられる")
    console.add_argument("--input-test", action="store_true", help="日本語入力だけを試す（モデルは使わない）")
    console.add_argument("--measure", action="store_true", help="読み込みと解放の秒数、Mac のメモリの様子を測る")
    console.add_argument("--rounds", type=int, default=2, help="--measure で繰り返す回数（既定 2）")
    console.add_argument("--report", action="store_true", help="記録を貼り付けられる表にする")
    console.add_argument("--sessions", type=int, default=1, help="--report で出す回数（既定は最後の 1 回）")
    console.set_defaults(func=_cmd_console)
    zing = sub.add_parser("zing", help="Zingularity の巡回と、投稿案の確かめ")
    zsub = zing.add_subparsers(dest="zing_command", required=True)
    zsub.add_parser("check", help="つながるか（キーが効くか）を確かめる。書き込まない")
    zsub.add_parser("patrol", help="巡回して投稿案を置く（送らない）")
    ztry = zsub.add_parser("try", help="投稿案を試し書きして表示する（つながず、置かない。Ollama が要る）")
    ztry.add_argument("--n", type=int, default=3, help="試し書きする数（既定 3）")
    ztry.add_argument("--reply", default=None, help="この文への返信を試し書きする（例: \"差し戻し、つらいよね\"）")
    zsub.add_parser("drafts", help="確かめ待ちの案を表示する")
    zsend = zsub.add_parser("send", help="案を 1 件送る（送る前に聞く）")
    zsend.add_argument("draft_id", help="案の番号（z0003 か 3）")
    zsend.add_argument("--yes", action="store_true", help="聞かずに送る（本文はそれでも表示する）")
    zreject = zsub.add_parser("reject", help="案をやめる")
    zreject.add_argument("draft_id", help="案の番号（z0003 か 3）")
    zreject.add_argument("--reason", default=None, help="やめた理由（任意。手元にだけ残る）")
    zing.set_defaults(func=_cmd_zing)
    args = parser.parse_args(argv)
    if args.settings is None:
        trial = args.command == "console" and not args.live
        args.settings = CONSOLE_SETTINGS_PATH if trial else DEFAULT_SETTINGS_PATH
    try:
        if _live_data_closed(args.settings):
            print("実機のデータフォルダは Claude Code の中では使えません。試すときは別のフォルダを作ります: "
                  "python3 -m dekimai --settings /tmp/dekimai-try/settings.toml init-data", file=sys.stderr)
            return 2
        return args.func(args)
    except ConfigError as e:
        print(f"設定のエラー: {e}", file=sys.stderr)
        return 2
    except AlreadyRunningError as e:
        print(str(e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

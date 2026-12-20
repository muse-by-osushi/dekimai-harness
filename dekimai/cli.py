"""コマンドライン。

    dekimai init-data   データフォルダ（既定 ~/dekimai-data）を作る
    dekimai check       設定とモデル設定を読んで中身を表示する
    dekimai once        郵便受けを 1 回だけ処理する
    dekimai run         見張りを動かし続ける
    dekimai ask 質問    モデルを 1 回だけ呼んで返事を表示する（つながるかの確認用）
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dekimai.config import DEFAULT_SETTINGS_PATH, ConfigError, load_model_config, load_settings

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_SETTINGS = REPO_ROOT / "settings.example.toml"
SOUL = REPO_ROOT / "soul.md"
PROMPTS = REPO_ROOT / "prompts"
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
    print(f"{Watcher(settings).run_once()} 通処理しました")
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dekimai", description="デキマイ ハーネス")
    parser.add_argument(
        "--settings", type=Path, default=DEFAULT_SETTINGS_PATH,
        help=f"設定ファイル（既定: {DEFAULT_SETTINGS_PATH}）",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-data", help="データフォルダを作る").set_defaults(func=_cmd_init_data)
    sub.add_parser("check", help="設定を読んで表示する").set_defaults(func=_cmd_check)
    sub.add_parser("once", help="郵便受けを 1 回だけ処理する").set_defaults(func=_cmd_once)
    sub.add_parser("run", help="見張りを動かし続ける").set_defaults(func=_cmd_run)
    ask = sub.add_parser("ask", help="モデルを 1 回だけ呼んで返事を表示する")
    ask.add_argument("question", help="聞くこと")
    ask.add_argument("--model", type=Path, default=None,
                     help="モデル設定（既定: 設定ファイルの model_config、無ければ models/qwen3.5-4b.toml）")
    ask.add_argument("--mode", choices=("madoguchi", "sagyo"), default="madoguchi", help="窓口モードか作業モードか")
    ask.add_argument("--no-system", action="store_true", help="決まり（prompts/）を渡さずに聞く")
    ask.set_defaults(func=_cmd_ask)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ConfigError as e:
        print(f"設定のエラー: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

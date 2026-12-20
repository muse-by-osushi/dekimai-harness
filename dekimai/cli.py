"""コマンドライン。

    dekimai init-data   データフォルダ（既定 ~/dekimai-data）を作る
    dekimai check       設定とモデル設定を読んで中身を表示する
    dekimai once        郵便受けを 1 回だけ処理する
    dekimai run         見張りを動かし続ける
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dekimai.config import DEFAULT_SETTINGS_PATH, ConfigError, load_model_config, load_settings

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_SETTINGS = REPO_ROOT / "settings.example.toml"
SOUL = REPO_ROOT / "soul.md"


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
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ConfigError as e:
        print(f"設定のエラー: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

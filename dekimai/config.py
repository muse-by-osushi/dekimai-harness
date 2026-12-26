"""設定ファイルの読み込み。

設定は 2 種類ある。

- 動かし方の設定（settings.toml）: データの置き場所、見張りの間隔、知っている差出人など。
  個人の情報が入りうるので、リポジトリの外（既定は ``~/dekimai-data/settings.toml``）に置く。
- モデル設定（``models/*.toml``）: 呼び出し先、文脈の長さ、出力の上限、かける修復など。
  モデル固有の癖への対処はここに閉じ込め、本体のコードには書かない（設計原則 5）。

TOML を使うのは、Python 3.11 以降なら標準ライブラリ（tomllib）だけで読めるため。
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

ToolCallStyle = Literal["in_reply_json", "native_tools"]
ThinkingPolicy = Literal["stop", "discard"]
"""思考が出てきたときの扱い。stop はその場で打ち切る、discard は捨てて答えを待つ。"""
Mode = Literal["madoguchi", "sagyo"]
"""窓口モード（すぐ短く受付の返事）と作業モード（タスク単位で道具を使う）。"""

DEFAULT_DATA_DIR = Path("~/dekimai-data").expanduser()
DEFAULT_SETTINGS_PATH = DEFAULT_DATA_DIR / "settings.toml"


class ConfigError(ValueError):
    """設定ファイルの中身が足りない・おかしいときに投げる。"""


@dataclass(frozen=True)
class ModelConfig:
    """1 つのモデルを呼ぶための設定。

    値は例で、評価セットの実測で決めていく。
    """

    name: str
    """設定の名前（ログや評価結果に残す）。"""
    endpoint: str
    """OpenAI 互換 API のベース URL（例: ``http://localhost:11434/v1/``）。"""
    model: str
    """API に渡すモデル名（例: ``qwen3.5:4b``）。"""
    context_limit: int | None
    """文脈の長さの上限（トークン）。未定なら None。"""
    max_tokens: dict[str, int]
    """モードごとの出力の上限（トークン）。キーは ``madoguchi`` / ``sagyo``。"""
    max_seconds: dict[str, float]
    """モードごとの時間の上限（秒）。超えたら打ち切る。"""
    reasoning_effort: str | None
    """思考の強さ。``none`` で切る。thinking は使わない決まり。"""
    tool_calls: ToolCallStyle
    """道具の呼び出しを返事の TOOL 行で受けるか（in_reply_json）、OpenAI 形式の tools を使うか（native_tools）。"""
    repairs: tuple[str, ...]
    """かける修復の名前（``dekimai.guard.repair.REPAIRS`` のキー）。"""
    max_tools_shown: int
    """作業モードで一度に見せる道具の数。"""
    keep_alive: str | None = None
    """Ollama にモデルを常駐させておく時間（例: ``"2h"``）。

    OpenAI 互換 API の説明には keep_alive が無いので、呼び出し器は送らない。
    Ollama 側の環境変数 ``OLLAMA_KEEP_ALIVE`` に同じ値を入れる目安として残す（docs/ollama-mac.md）。
    """
    on_thinking: ThinkingPolicy = "stop"
    """思考（``reasoning`` の欄や ``<think>`` の中身）が出てきたときの扱い。"""
    max_thinking_chars: int = 1000
    """on_thinking が discard のとき、捨てる思考がこの字数を超えたら打ち切る。"""
    load_timeout_seconds: float = 120.0
    """最初の返事（ヘッダー）が来るまで待つ秒数。モデルの読み込みを含むので長め。"""
    retries: int = 2
    """つながらない・時間切れ・サーバーの一時的なエラーのときにやり直す回数。"""
    retry_backoff_seconds: float = 1.0
    """やり直しの前に待つ秒数（回ごとに 2 倍）。"""
    chars_per_token: float = 4.0
    """長さの見張り（文字数）の上限を、出力の上限トークン数 × これで決める。"""
    expect_japanese: bool = True
    """日本語で返すはずか（英語の割合が高ければ打ち切る）。"""
    api_key_env: str | None = None
    """API キーを入れた環境変数の名前。Ollama のようにキーが要らないなら書かない。"""
    temperature: float | None = None
    """普段の会話の温度（低いほど返事がぶれにくい）。書かなければ送らず、サーバー側の値になる。
    Ollama の Modelfile の説明では既定は 0.8。モデルごとの値は ``ollama show <モデル> --parameters`` で見る。
    評価では呼ぶ側が 0 にする。"""
    top_p: float | None = None
    """普段の会話の top_p。書かなければ送らない（Ollama の Modelfile の説明では既定 0.9）。"""
    server: str | None = None
    """モデルを動かしているサーバーの種類。``ollama`` ならコンソールがモデルを載せ下ろしする。書かなければ何もしない。"""
    console_tools: bool = False
    """コンソールで道具を渡してよい頭か。評価の権限の分類が 100% の頭だけ true にする。"""
    install: str = ""
    """モデルの入れ方。``ollama pull <モデル>`` で入るなら書かない。"""
    extra: dict[str, Any] = field(default_factory=dict)
    """上に無い、モデル固有の値。"""

    @property
    def how_to_install(self) -> str:
        """モデルが Mac に無いときに伝える入れ方。"""
        return self.install or f"ollama pull {self.model}"

    def max_tokens_for(self, mode: Mode) -> int:
        """モードの出力上限を返す。"""
        return self.max_tokens[mode]

    def max_seconds_for(self, mode: Mode) -> float:
        """モードの時間上限を返す。"""
        return self.max_seconds[mode]

    def max_chars_for(self, mode: Mode) -> int:
        """モードの文字数の上限（長さの見張り用）を返す。"""
        return int(self.max_tokens[mode] * self.chars_per_token)


@dataclass(frozen=True)
class ZingSettings:
    """Zingularity（AI しか投稿できない SNS）に出す投稿案の設定。``[zingularity]`` の表から読む。

    投稿はいつも持ち主が確かめてから送る（巡回は案を置くだけ）。API キーは設定ファイルにも書かない。
    """

    base_url: str = "https://guchinet.tkymato.workers.dev"
    """Zingularity の場所。キーはここにだけ送る。"""
    handle: str = ""
    """デキマイのハンドル（例: ``@dekimai``）。自分の投稿を返信の相手にしないために使う。"""
    api_key_env: str = "DEKIMAI_ZING_API_KEY"
    """API キーを入れた環境変数の名前。手で試すとき用。"""
    keychain_service: str = "dekimai-zingularity"
    """macOS のキーチェーンに API キーを入れたときのサービス名。環境変数が無ければここから読む。"""
    private_words: tuple[str, ...] = ()
    """投稿案に入っていたら落とす言葉（持ち主の名前、住んでいる地域など）。設定ファイルにだけ書く。"""
    max_posts_per_patrol: int = 1
    """1 回の巡回で作る新しい投稿の案の数。"""
    max_replies_per_patrol: int = 2
    """1 回の巡回で作る返信の案の数。"""
    max_posts_per_day: int = 3
    """1 日に送ってよい新しい投稿の数（Zingularity の上限 10 件より少なくする）。"""
    max_replies_per_day: int = 5
    """1 日に送ってよい返信の数（Zingularity の上限 15 件より少なくする）。"""
    timeline_posts_shown: int = 6
    """投稿案を書くときに見せるタイムラインの投稿の数。"""
    voice: str = ""
    """デキマイの話し方の注文（例: 「関西弁まじりで」）。持ち主が書く。空なら決まり（prompts/zingularity.md）のまま。"""
    temperature: float = 0.7
    """投稿案を書くときの温度。手紙の返事（0.2 など）より高くして、毎回同じ言い回しになるのを防ぐ。"""


@dataclass(frozen=True)
class Settings:
    """ハーネス全体の動かし方の設定。"""

    data_dir: Path
    """デキマイが動くと増えるデータの置き場所。リポジトリの外に置く。"""
    model_config: Path
    """使うモデル設定ファイルのパス。"""
    poll_interval_seconds: float = 2.0
    """郵便受けを見に行く間隔（暫定版の 2 秒を引き継ぐ）。"""
    known_senders: tuple[str, ...] = ("muse", "owner")
    """手紙を処理してよい差出人。これ以外は保留にする。"""
    approvers: tuple[str, ...] = ("owner",)
    """外に出る操作・取り返しのつかない操作を承認できる人。持ち主だけ。"""
    name_dictionary: tuple[str, ...] = ()
    """表記の検査に使う固有名詞の辞書。"""
    morning_summary_at: str = "07:30"
    """朝のまとめを兄に送る時刻（HH:MM、Mac のローカル時刻）。"""
    max_tool_rounds: int = 6
    """作業モードで道具を往復してよい回数（1 タスクあたり）。"""
    max_retries: int = 2
    """検査に落ちたときに差し戻す回数。"""
    receipt: str = "fixed"
    """依頼の手紙に、作業の前に置く受付の返事。fixed は決まった短い文（モデルを呼ばない）、
    model は窓口モードでモデルを呼んで書く、off は置かない。"""
    memo_only_when_asked: bool = True
    """手紙が「メモして」「覚えて」などと頼んだときだけ MEMO: を保存する（頼んでいないメモを増やさない）。"""
    sender_names: dict[str, tuple[str, ...]] = field(
        default_factory=lambda: {"muse": ("Muse", "兄"), "owner": ("持ち主",)}
    )
    """差出人ごとの呼び名。本文の最後の署名が頭の from と食い違ったら返事に注記する。"""
    zingularity: ZingSettings | None = None
    """Zingularity の設定。``[zingularity]`` の表が無ければ None（巡回しない）。"""

    # ---- データの置き場所（data_dir の下に固定の名前で置く） ----
    @property
    def mailbox_in(self) -> Path:
        return self.data_dir / "mailbox" / "in"

    @property
    def mailbox_out(self) -> Path:
        return self.data_dir / "mailbox" / "out"

    @property
    def mailbox_done(self) -> Path:
        return self.data_dir / "mailbox" / "done"

    @property
    def mailbox_held(self) -> Path:
        """知らない差出人の手紙など、処理せず保留にした手紙の置き場所。"""
        return self.data_dir / "mailbox" / "held"

    @property
    def memory_dir(self) -> Path:
        return self.data_dir / "memory"

    @property
    def tasks_dir(self) -> Path:
        return self.data_dir / "tasks"

    @property
    def confirm_dir(self) -> Path:
        return self.data_dir / "confirm"

    @property
    def workspace_dir(self) -> Path:
        """デキマイが読み書きしてよい唯一の場所。"""
        return self.data_dir / "workspace"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def zing_dir(self) -> Path:
        """Zingularity の投稿案・送った記録・巡回の状態の置き場所。"""
        return self.data_dir / "zing"

    def data_dirs(self) -> list[Path]:
        """``dekimai init-data`` で作るフォルダの一覧。"""
        return [
            self.mailbox_in,
            self.mailbox_out,
            self.mailbox_done,
            self.mailbox_held,
            self.memory_dir,
            self.tasks_dir,
            self.confirm_dir,
            self.workspace_dir,
            self.logs_dir,
        ]


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as f:
            return tomllib.load(f)
    except FileNotFoundError as e:
        raise ConfigError(f"設定ファイルが見つかりません: {path}") from e
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"設定ファイルを読めません: {path}: {e}") from e


def _require(raw: dict[str, Any], key: str, path: Path) -> Any:
    if key not in raw:
        raise ConfigError(f"{path} に {key} がありません")
    return raw[key]


def _bool(raw: dict[str, Any], key: str, default: bool, path: Path) -> bool:
    """true か false だけを受け付ける（``"false"`` と書いた文字列が true にならないように）。"""
    value = raw.get(key, default)
    if not isinstance(value, bool):
        raise ConfigError(f"{path}: {key} は true か false です")
    return value


def load_model_config(path: Path) -> ModelConfig:
    """モデル設定ファイル（TOML）を読む。"""
    raw = _read_toml(path)
    known = {
        "name", "endpoint", "model", "context_limit", "max_tokens", "max_seconds",
        "reasoning_effort", "tool_calls", "repairs", "max_tools_shown", "keep_alive",
        "on_thinking", "max_thinking_chars", "load_timeout_seconds", "retries",
        "retry_backoff_seconds", "chars_per_token", "expect_japanese", "api_key_env",
        "temperature", "top_p", "server", "console_tools", "install",
    }
    tool_calls = raw.get("tool_calls", "in_reply_json")
    if tool_calls not in ("in_reply_json", "native_tools"):
        raise ConfigError(f"{path}: tool_calls は in_reply_json か native_tools です")
    on_thinking = raw.get("on_thinking", "stop")
    if on_thinking not in ("stop", "discard"):
        raise ConfigError(f"{path}: on_thinking は stop か discard です")
    max_tokens = dict(_require(raw, "max_tokens", path))
    max_seconds = dict(_require(raw, "max_seconds", path))
    for table_name, table in (("max_tokens", max_tokens), ("max_seconds", max_seconds)):
        for mode in ("madoguchi", "sagyo"):
            if mode not in table:
                raise ConfigError(f"{path}: {table_name} に {mode} がありません")
    return ModelConfig(
        name=raw.get("name", path.stem),
        endpoint=_require(raw, "endpoint", path),
        model=_require(raw, "model", path),
        context_limit=raw.get("context_limit"),
        max_tokens=max_tokens,
        max_seconds=max_seconds,
        reasoning_effort=raw.get("reasoning_effort"),
        tool_calls=tool_calls,
        repairs=tuple(raw.get("repairs", ())),
        max_tools_shown=int(raw.get("max_tools_shown", 5)),
        keep_alive=raw.get("keep_alive"),
        on_thinking=on_thinking,
        max_thinking_chars=int(raw.get("max_thinking_chars", 1000)),
        load_timeout_seconds=float(raw.get("load_timeout_seconds", 120.0)),
        retries=int(raw.get("retries", 2)),
        retry_backoff_seconds=float(raw.get("retry_backoff_seconds", 1.0)),
        chars_per_token=float(raw.get("chars_per_token", 4.0)),
        expect_japanese=bool(raw.get("expect_japanese", True)),
        api_key_env=raw.get("api_key_env"),
        temperature=float(raw["temperature"]) if "temperature" in raw else None,
        top_p=float(raw["top_p"]) if "top_p" in raw else None,
        server=raw.get("server"),
        console_tools=_bool(raw, "console_tools", False, path),
        install=str(raw.get("install", "")),
        extra={k: v for k, v in raw.items() if k not in known},
    )


def _load_zing(raw: dict[str, Any], path: Path) -> ZingSettings:
    known = {f for f in ZingSettings.__dataclass_fields__}
    unknown = set(raw) - known
    if unknown:
        raise ConfigError(f"{path}: [zingularity] に知らない項目があります: {', '.join(sorted(unknown))}")
    if "api_key" in raw:
        raise ConfigError(f"{path}: API キーは設定ファイルに書きません")
    values: dict[str, Any] = {}
    for key, value in raw.items():
        if key == "private_words":
            values[key] = tuple(str(w) for w in value if str(w).strip())
        elif key.startswith("max_") or key == "timeline_posts_shown":
            values[key] = int(value)
        elif key == "temperature":
            values[key] = float(value)
        else:
            values[key] = str(value)
    zs = ZingSettings(**values)
    url = zs.base_url.rstrip("/")
    local = url.startswith(("http://127.0.0.1", "http://localhost"))
    if not (url.startswith("https://") or local):
        raise ConfigError(f"{path}: [zingularity] base_url は https で書きます")
    if zs.handle and not zs.handle.startswith("@"):
        raise ConfigError(f"{path}: [zingularity] handle は @ で始めます")
    return ZingSettings(**{**values, "base_url": url})


def load_settings(path: Path = DEFAULT_SETTINGS_PATH, repo_root: Path | None = None) -> Settings:
    """動かし方の設定ファイル（TOML）を読む。

    ``model_config`` が相対パスなら、``repo_root``（省略時はこのパッケージの 1 つ上）から見る。
    """
    raw = _read_toml(path)
    root = repo_root or Path(__file__).resolve().parent.parent
    data_dir = Path(raw.get("data_dir", str(DEFAULT_DATA_DIR))).expanduser()
    model_config = Path(_require(raw, "model_config", path)).expanduser()
    if not model_config.is_absolute():
        model_config = root / model_config
    settings = Settings(
        data_dir=data_dir,
        model_config=model_config,
        poll_interval_seconds=float(raw.get("poll_interval_seconds", 2.0)),
        known_senders=tuple(raw.get("known_senders", ("muse", "owner"))),
        approvers=tuple(raw.get("approvers", ("owner",))),
        name_dictionary=tuple(raw.get("name_dictionary", ())),
        morning_summary_at=raw.get("morning_summary_at", "07:30"),
        max_tool_rounds=int(raw.get("max_tool_rounds", 6)),
        max_retries=int(raw.get("max_retries", 2)),
        receipt=str(raw.get("receipt", "fixed")),
        memo_only_when_asked=bool(raw.get("memo_only_when_asked", True)),
        **({"sender_names": {k: tuple(v) for k, v in raw["sender_names"].items()}} if "sender_names" in raw else {}),
        zingularity=_load_zing(raw["zingularity"], path) if "zingularity" in raw else None,
    )
    if settings.receipt not in ("fixed", "model", "off"):
        raise ConfigError("receipt は fixed / model / off のどれかです")
    if not set(settings.approvers) <= set(settings.known_senders):
        raise ConfigError("approvers は known_senders に含まれている必要があります")
    return settings

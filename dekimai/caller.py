"""呼び出し器: OpenAI 互換 API（/v1/chat/completions）だけを話す。

今は Ollama（http://localhost:11434/v1/）、将来は llama.cpp のサーバーで動かす
Muse Glimmer 30B を、同じ呼び出し方で使えるようにする。モデルごとの違いは
``ModelConfig`` に閉じ込め、ここには書かない。

- ストリーミングで受け取り、``StopGuard`` で長さ・時間・繰り返しを見て打ち切る。
- thinking は使わない。``reasoning_effort`` は設定の値をそのまま渡す（既定は none）。
- 普通の返事は文章のまま受け取る（毎回 JSON にはしない）。``json_schema`` は評価などで
  形を固定したいときだけ渡す。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from dekimai.config import Mode, ModelConfig
from dekimai.guard.stop import StopReason


@dataclass
class CallResult:
    text: str
    finish_reason: str | None
    stopped_by: StopReason | None = None
    elapsed_seconds: float = 0.0
    usage: dict[str, Any] = field(default_factory=dict)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    """native_tools のモデルが返した tools 呼び出し。"""


def build_payload(
    config: ModelConfig,
    messages: list[dict[str, Any]],
    mode: Mode,
    json_schema: dict[str, Any] | None = None,
    tools: list[dict[str, Any]] | None = None,
    seed: int | None = None,
    temperature: float | None = None,
) -> dict[str, Any]:
    """/v1/chat/completions に送る中身を組み立てる。

    評価のときは seed を固定し temperature を 0 にして、普段の会話と分ける。
    """
    payload: dict[str, Any] = {
        "model": config.model,
        "messages": messages,
        "max_tokens": config.max_tokens_for(mode),
        "stream": True,
    }
    if config.reasoning_effort is not None:
        payload["reasoning_effort"] = config.reasoning_effort
    if json_schema is not None:
        payload["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "reply", "schema": json_schema},
        }
    if tools and config.tool_calls == "native_tools":
        payload["tools"] = tools
    if seed is not None:
        payload["seed"] = seed
    if temperature is not None:
        payload["temperature"] = temperature
    return payload


class ChatCaller:
    """モデルを呼ぶ。呼び出しは常に 1 本だけ（8GB に収めるため）。"""

    def __init__(self, config: ModelConfig) -> None:
        self.config = config

    def chat(
        self,
        messages: list[dict[str, Any]],
        mode: Mode,
        json_schema: dict[str, Any] | None = None,
        tools: list[dict[str, Any]] | None = None,
        seed: int | None = None,
        temperature: float | None = None,
    ) -> CallResult:
        """モデルを呼び、打ち切りを見張りながら全文を受け取る。

        TODO:
        - urllib.request で ``{endpoint}chat/completions`` に POST し、SSE の ``data:`` 行を読む。
        - 断片ごとに ``StopGuard.feed`` を呼び、理由が返ったら接続を閉じて打ち切る。
        - Ollama の互換 API で response_format の json_schema と reasoning_effort=none が
          qwen3.5 に効くかは未確認。評価セットで確かめる。
        """
        raise NotImplementedError

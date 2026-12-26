"""呼び出し器: OpenAI 互換 API（/v1/chat/completions）だけを話す。

今は Ollama（http://localhost:11434/v1/）、将来は llama.cpp のサーバーで動かす
Muse Glimmer 30B を、同じ呼び出し方で使えるようにする。モデルごとの違いは
``ModelConfig`` に閉じ込め、ここには書かない。

- ストリーミング（SSE）で受け取り、``StopGuard`` で長さ・時間・繰り返しを見て打ち切る。
- 出力の上限は ``max_tokens``（サーバー側）と文字数（こちら側）の二重にかける。
- thinking は使わない。``reasoning_effort`` は設定の値をそのまま渡す（既定は none）。
  それでも思考が出てきたら、``on_thinking`` に従って打ち切るか捨てる。
  思考は ``delta.reasoning``（Ollama）、``delta.reasoning_content``（llama.cpp など）、
  本文の中の ``<think>…</think>`` のどれで来ても同じに扱う。
- つながらない・時間切れ・サーバーの一時的なエラーは、決まった回数だけやり直す。
  モデル名の間違いなど、やり直しても直らないエラーはすぐ ``CallerError`` で返す。
- 普通の返事は文章のまま受け取る（毎回 JSON にはしない）。``json_schema`` は評価などで
  形を固定したいときだけ渡す。

Ollama の OpenAI 互換 API の形は https://docs.ollama.com/api/openai-compatibility と
https://docs.ollama.com/api/openai-chat-completions で確かめた（2026-12-21）。
ストリーミングの ``delta`` に思考がどの欄で来るかは説明に無いので、両方の名前を見る。
"""

from __future__ import annotations

import json
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

from dekimai.config import Mode, ModelConfig
from dekimai.guard.stop import StopGuard, StopReason

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
_THINK_OPEN = "<think>"
_THINK_CLOSE = "</think>"


@dataclass
class CallResult:
    text: str
    """答えの本文。思考は含まない。打ち切ったときはそこまでの分。"""
    finish_reason: str | None
    """サーバーが返した終わり方（stop / length / tool_calls）。打ち切ったときは None。"""
    stopped_by: StopReason | None = None
    elapsed_seconds: float = 0.0
    usage: dict[str, Any] = field(default_factory=dict)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    """native_tools のモデルが返した tools 呼び出し。"""
    thinking_chars: int = 0
    """捨てた思考の字数。0 でなければ reasoning_effort が効いていない。"""
    attempts: int = 1
    """やり直しを含めて何回呼んだか。"""

    @property
    def hit_token_limit(self) -> bool:
        """サーバー側の出力上限（max_tokens）で切れたか。"""
        return self.finish_reason == "length"


class CallerError(RuntimeError):
    """モデルを呼べなかった。``message`` は持ち主が読んで直せる日本語にする。"""

    def __init__(self, kind: str, message: str, *, status: int | None = None, retryable: bool = False) -> None:
        super().__init__(message)
        self.kind = kind
        """connect / timeout / http / bad_response / interrupted のどれか。"""
        self.message = message
        self.status = status
        self.retryable = retryable

    def __str__(self) -> str:
        return self.message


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
        # 最後にトークン数を 1 回だけ返してもらう（記録に残すため）
        "stream_options": {"include_usage": True},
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
    # 呼ぶ側が温度を決めなければ（評価以外）、モデル設定の値を使う
    if temperature is None:
        temperature = config.temperature
    if temperature is not None:
        payload["temperature"] = temperature
    if config.top_p is not None:
        payload["top_p"] = config.top_p
    return payload


class ThinkSplitter:
    """本文の断片を、答えと ``<think>…</think>`` の中身に分ける。

    タグが断片の境目で割れていても正しく分ける。
    """

    def __init__(self) -> None:
        self._inside = False
        self._pending = ""

    def feed(self, chunk: str) -> tuple[str, str]:
        """断片を足し、(答えの分, 思考の分) を返す。"""
        text = self._pending + chunk
        self._pending = ""
        answer: list[str] = []
        thinking: list[str] = []
        while text:
            tag = _THINK_CLOSE if self._inside else _THINK_OPEN
            out = thinking if self._inside else answer
            i = text.find(tag)
            if i >= 0:
                out.append(text[:i])
                text = text[i + len(tag):]
                self._inside = not self._inside
                continue
            # 末尾がタグの書き出しと重なるなら、次の断片まで持っておく
            keep = 0
            for n in range(min(len(tag) - 1, len(text)), 0, -1):
                if tag.startswith(text[-n:]):
                    keep = n
                    break
            out.append(text[: len(text) - keep])
            self._pending = text[len(text) - keep:]
            text = ""
        return "".join(answer), "".join(thinking)

    def flush(self) -> tuple[str, str]:
        """最後に残った分を返す。"""
        rest, self._pending = self._pending, ""
        return ("", rest) if self._inside else (rest, "")


def _error_message_from_body(body: bytes) -> str:
    """{"error": {"message": ...}} と {"error": "..."} のどちらの形でも読む。"""
    text = body.decode("utf-8", errors="replace")
    try:
        data = json.loads(text)
    except ValueError:
        return text.strip()[:300]
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        return str(err.get("message", "")).strip()
    if isinstance(err, str):
        return err.strip()
    return str(data)[:300]


class ChatCaller:
    """モデルを呼ぶ。呼び出しは常に 1 本だけ（8GB に収めるため）。"""

    def __init__(
        self,
        config: ModelConfig,
        *,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.config = config
        self._sleep = sleep
        self._clock = clock
        base = config.endpoint if config.endpoint.endswith("/") else config.endpoint + "/"
        self.url = urllib.parse.urljoin(base, "chat/completions")
        host = urllib.parse.urlsplit(self.url).hostname or ""
        handlers: list[Any] = []
        if host in _LOCAL_HOSTS:
            # 手元のサーバーにはプロキシを通さない（環境変数のプロキシで localhost が止まるのを防ぐ）
            handlers.append(urllib.request.ProxyHandler({}))
        self._opener = urllib.request.build_opener(*handlers)

    def chat(
        self,
        messages: list[dict[str, Any]],
        mode: Mode,
        json_schema: dict[str, Any] | None = None,
        tools: list[dict[str, Any]] | None = None,
        seed: int | None = None,
        temperature: float | None = None,
        on_text: Callable[[str | None], None] | None = None,
    ) -> CallResult:
        """モデルを呼び、打ち切りを見張りながら全文を受け取る。

        打ち切りは失敗ではなく、``stopped_by`` に理由を入れて返す（やり直すかは呼んだ側が決める。
        短い指示は ``guard.stop.RETRY_AFTER_STOP_INSTRUCTION``）。
        呼べなかったときは、やり直しを使い切ってから ``CallerError`` を投げる。

        ``on_text`` は、届いた答えの文字をその場で受け取る口（コンソールの下書きの表示用）。
        呼び始めるたびに None を 1 回渡すので、受け取る側はそこで前の分を捨てる。検査の前の文字なので、
        返事として扱ってはいけない。思考は渡さない。
        """
        payload = build_payload(self.config, messages, mode, json_schema, tools, seed, temperature)
        started = self._clock()
        attempts = 0
        while True:
            attempts += 1
            try:
                if on_text is not None:
                    on_text(None)
                result = self._call_once(payload, mode, on_text)
            except CallerError as e:
                if not e.retryable or attempts > self.config.retries:
                    if e.retryable and attempts > 1:
                        e.message = f"{e.message}（{attempts} 回試しました）"
                    raise
                self._sleep(self.config.retry_backoff_seconds * (2 ** (attempts - 1)))
                continue
            result.attempts = attempts
            result.elapsed_seconds = self._clock() - started
            return result

    # ---- 1 回分の呼び出し ----

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
        if self.config.api_key_env:
            key = os.environ.get(self.config.api_key_env)
            if key:
                headers["Authorization"] = f"Bearer {key}"
        return headers

    def _timeout_error(self, where: str) -> CallerError:
        return CallerError(
            "timeout",
            f"{where}{self.config.load_timeout_seconds:.0f} 秒待ってもモデルから返事がありません（{self.url}）。"
            "モデルの読み込みに時間がかかっているか、Mac のメモリが足りない可能性があります。",
            retryable=True,
        )

    def _open(self, payload: dict[str, Any]) -> Any:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.url, data=data, headers=self._headers(), method="POST")
        try:
            return self._opener.open(req, timeout=self.config.load_timeout_seconds)
        except urllib.error.HTTPError as e:
            raise self._http_error(e.code, e.read()) from e
        except urllib.error.URLError as e:
            if isinstance(e.reason, (socket.timeout, TimeoutError)):
                raise self._timeout_error("") from e
            raise CallerError(
                "connect",
                f"{self.url} につながりません（{e.reason}）。Ollama が起動しているか確かめてください。",
                retryable=True,
            ) from e
        except (socket.timeout, TimeoutError) as e:
            raise self._timeout_error("") from e
        except ConnectionError as e:
            raise CallerError("connect", f"{self.url} との接続が切れました（{e}）。", retryable=True) from e

    def _http_error(self, status: int, body: bytes) -> CallerError:
        detail = _error_message_from_body(body) or "説明なし"
        if status == 404:
            return CallerError(
                "http",
                f"モデル {self.config.model} が見つかりません（{detail}）。"
                f"`ollama pull {self.config.model}` で取得したか、モデル設定の model の名前を確かめてください。",
                status=status,
            )
        retryable = status in (408, 429) or status >= 500
        return CallerError("http", f"サーバーがエラーを返しました（{status}）: {detail}", status=status,
                           retryable=retryable)

    def _call_once(self, payload: dict[str, Any], mode: Mode,
                   on_text: Callable[[str | None], None] | None = None) -> CallResult:
        resp = self._open(payload)
        # 時間の見張りは返事が届き始めてから数える（モデルの読み込みは load_timeout_seconds で見る）
        guard = StopGuard(
            max_chars=self.config.max_chars_for(mode),
            max_seconds=self.config.max_seconds_for(mode),
            expect_japanese=self.config.expect_japanese,
            started_at=self._clock(),
        )
        splitter = ThinkSplitter()
        thinking_chars = 0
        finish_reason: str | None = None
        usage: dict[str, Any] = {}
        tool_parts: dict[int, dict[str, Any]] = {}
        stopped: StopReason | None = None

        def take_thinking(text: str) -> StopReason | None:
            nonlocal thinking_chars
            if not text.strip():
                # 中身の無い <think></think> や改行だけなら気にしない
                return None
            thinking_chars += len(text.strip())
            if self.config.on_thinking == "stop" or thinking_chars > self.config.max_thinking_chars:
                return StopReason.THINKING
            # 捨てる思考も時間の上限には数える
            return guard.check(self._clock())

        try:
            for event in self._events(resp):
                if "error" in event:
                    msg = _error_message_from_body(json.dumps(event).encode("utf-8"))
                    raise CallerError("http", f"返事の途中でサーバーがエラーを返しました: {msg}", retryable=True)
                if event.get("usage"):
                    usage = event["usage"]
                for choice in event.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if choice.get("finish_reason"):
                        finish_reason = choice["finish_reason"]
                    for part in delta.get("tool_calls") or []:
                        _merge_tool_call(tool_parts, part)
                    stopped = take_thinking(delta.get("reasoning") or delta.get("reasoning_content") or "")
                    if stopped:
                        break
                    answer, thought = splitter.feed(delta.get("content") or "")
                    stopped = take_thinking(thought)
                    if stopped:
                        break
                    if on_text is not None and answer:
                        on_text(answer)
                    stopped = guard.feed(answer, self._clock())
                    if stopped:
                        break
                if stopped:
                    break
        except (socket.timeout, TimeoutError) as e:
            raise self._timeout_error("返事の途中で ") from e
        except OSError as e:
            raise CallerError("interrupted", f"返事の途中で接続が切れました（{e}）。", retryable=True) from e
        finally:
            resp.close()

        if not stopped:
            answer, thought = splitter.flush()
            guard.text += answer
            thinking_chars += len(thought.strip())
        text = guard.text.strip()
        if not stopped and not text and not tool_parts and thinking_chars:
            # 思考だけで終わり、答えが無い
            stopped = StopReason.THINKING
        return CallResult(
            text=text,
            finish_reason=None if stopped else finish_reason,
            stopped_by=stopped,
            usage=usage,
            tool_calls=[tool_parts[i] for i in sorted(tool_parts)],
            thinking_chars=thinking_chars,
        )

    def _events(self, resp: Any) -> Iterator[dict[str, Any]]:
        """SSE の ``data:`` 行を 1 つずつ JSON にして返す。``[DONE]`` で終わる。"""
        for raw in resp:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[len("data:"):].strip()
            if data == "[DONE]":
                return
            try:
                event = json.loads(data)
            except ValueError as e:
                raise CallerError("bad_response", f"サーバーの返事を読めません: {data[:200]}") from e
            if isinstance(event, dict):
                yield event


def _merge_tool_call(parts: dict[int, dict[str, Any]], part: dict[str, Any]) -> None:
    """ストリーミングで分かれて届く tools 呼び出しを index ごとにつなぐ。"""
    i = int(part.get("index", len(parts)))
    cur = parts.setdefault(i, {"id": None, "type": "function", "function": {"name": "", "arguments": ""}})
    if part.get("id"):
        cur["id"] = part["id"]
    fn = part.get("function") or {}
    if fn.get("name"):
        cur["function"]["name"] += fn["name"]
    if fn.get("arguments"):
        cur["function"]["arguments"] += fn["arguments"]

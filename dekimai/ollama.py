"""モデルの載せ下ろし: Ollama に、先に読み込む・下ろす・いま何が載っているかを頼む。

会話そのものは OpenAI 互換 API（``dekimai/caller.py``）のまま。載せ下ろしだけは互換 API に決まりが無いので、
Ollama 自身の API を使う。ほかのサーバー（将来の llama.cpp など）では使わない（モデル設定の ``server`` で選ぶ）。

- 先に読み込む: ``POST /api/generate`` に、本文なしで ``keep_alive`` を付けて送る
- 下ろす: 同じ口に ``keep_alive: 0`` を送る。返事を作っている最中なら、終わってから下りる
- いま載っているもの: ``GET /api/ps``。入れてあるもの: ``GET /api/tags``

https://docs.ollama.com/faq と https://docs.ollama.com/api で確かめた（2026-12-26）。
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

KEEP_ALIVE = "10m"
"""コンソールで使う間の常駐時間。使わなければこの時間で自分から下りる（急に閉じたときの保険）。"""
GONE_TIMEOUT_SECONDS = 20.0
"""下ろすよう頼んでから、消えたのを待つ秒数。"""


class HostError(RuntimeError):
    """載せ下ろしができなかった。文は持ち主が読んで直せる日本語にする。"""


@dataclass(frozen=True)
class Loaded:
    name: str
    size: int
    """使っているメモリ（バイト）。"""


def same_model(a: str, b: str) -> bool:
    """``qwen3.5`` と ``qwen3.5:latest`` のような書き方の違いをそろえて比べる。"""
    def norm(x: str) -> str:
        x = x.strip().lower()
        return x if ":" in x.rsplit("/", 1)[-1] else x + ":latest"

    return norm(a) == norm(b)


class OllamaHost:
    def __init__(self, endpoint: str, *, load_timeout: float = 180.0, sleep: Callable[[float], None] = time.sleep) -> None:
        parts = urllib.parse.urlsplit(endpoint)
        self.base = f"{parts.scheme}://{parts.netloc}"
        self.load_timeout = load_timeout
        self._sleep = sleep
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _ask(self, path: str, body: dict[str, Any] | None = None, timeout: float = 10.0) -> dict[str, Any]:
        data = None if body is None else json.dumps({"stream": False, **body}).encode("utf-8")
        req = urllib.request.Request(self.base + path, data=data, headers={"Content-Type": "application/json"})
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                got = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", errors="replace")[:200]
            raise HostError(f"Ollama がエラーを返しました（{e.code}）: {detail}") from e
        except (urllib.error.URLError, OSError) as e:
            raise HostError(f"{self.base} につながりません（{getattr(e, 'reason', e)}）。"
                            "Ollama が動いているか確かめてください。") from e
        except ValueError as e:
            raise HostError("Ollama の返事を読めませんでした。") from e
        return got if isinstance(got, dict) else {}

    def loaded(self) -> list[Loaded]:
        """いま載っているモデル。"""
        return [Loaded(str(m.get("name") or m.get("model") or ""), int(m.get("size") or 0))
                for m in self._ask("/api/ps").get("models") or []]

    def is_loaded(self, model: str) -> bool:
        return any(same_model(m.name, model) for m in self.loaded())

    def is_pulled(self, model: str) -> bool:
        """この Mac に入れてあるか。"""
        return any(same_model(str(m.get("name") or m.get("model") or ""), model)
                   for m in self._ask("/api/tags").get("models") or [])

    def version(self) -> str:
        return str(self._ask("/api/version").get("version") or "?")

    def load(self, model: str, keep_alive: str = KEEP_ALIVE) -> float:
        """読み込んで、かかった秒数を返す。もう載っていれば、常駐時間だけが延びる。"""
        started = time.monotonic()
        self._ask("/api/generate", {"model": model, "keep_alive": keep_alive}, timeout=self.load_timeout)
        return time.monotonic() - started

    def request_unload(self, model: str, timeout: float = 10.0) -> None:
        self._ask("/api/generate", {"model": model, "keep_alive": 0}, timeout=timeout)

    def unload(self, model: str, wait: float = GONE_TIMEOUT_SECONDS) -> tuple[bool, float]:
        """下ろすよう頼み、一覧から消えるまで待つ。(消えたか, かかった秒数) を返す。"""
        started = time.monotonic()
        if not self.is_loaded(model):  # 載っていないものに頼むと、読み込みが起きるおそれがある
            return True, 0.0
        self.request_unload(model)
        while self.is_loaded(model):
            if time.monotonic() - started >= wait:
                return False, time.monotonic() - started
            self._sleep(0.3)
        return True, time.monotonic() - started

    def clear_others(self, model: str, wait: float = GONE_TIMEOUT_SECONDS) -> list[str]:
        """``model`` 以外に載っているものを下ろし、その名前を返す。2 つの頭を同時に載せないため。

        ほかの仕事が使っている最中で下りなければ HostError。
        """
        gone = []
        for other in self.loaded():
            if same_model(other.name, model):
                continue
            ok, _ = self.unload(other.name, wait)
            if not ok:
                raise HostError(f"{other.name} がまだ使われていて下りません。2 つ同時には載せないので、待ってからやり直してください。")
            gone.append(other.name)
        return gone

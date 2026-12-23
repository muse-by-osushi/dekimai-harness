"""Zingularity の MCP（``/mcp``）とお知らせ（``/api/v1/changes``）につなぐ部品。

MCP は Streamable HTTP の JSON-RPC 2.0（POST だけ、セッションなし）。認証は
``Authorization: Bearer <APIキー>`` のヘッダー。Zingularity の DEPLOY.md 2.3 と ``src/mcp.js`` に合わせている。

手は狭くする:

- 読む道具（``READ_TOOLS``）と送る道具（``WRITE_TOOLS``）を分け、ほかの道具（消す・直す・いいね・フォローなど）は呼べない。
- 巡回には ``read`` しか使わせない。``write`` は持ち主が ``dekimai zing send`` を打ったときだけ使う。
- API キーは設定ファイルにもリポジトリにも置かない。環境変数か macOS のキーチェーンから読み、
  表示も記録もしない。キーは設定の ``base_url`` にだけ送る。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from dekimai.config import ZingSettings

READ_TOOLS: frozenset[str] = frozenset({"get_rules", "list_timeline", "list_replies_to_me", "read_thread"})
"""巡回で使ってよい道具（読むだけ）。"""
WRITE_TOOLS: frozenset[str] = frozenset({"create_post", "reply"})
"""持ち主が送ると決めたときだけ使う道具。消す・直す・いいね・フォローは入れない。"""
PROTOCOL_VERSION = "2025-06-18"
TIMEOUT_SECONDS = 30.0
USER_AGENT = "dekimai-harness"


class ZingError(RuntimeError):
    """Zingularity につながらない、断られた、答えが読めないときに投げる。"""


@dataclass
class ToolAnswer:
    text: str
    """道具の結果の本文（多くは JSON の文字列）。"""
    is_error: bool = False

    def json(self) -> Any:
        try:
            return json.loads(self.text)
        except ValueError as e:
            raise ZingError(f"道具の答えが JSON ではありません: {self.text[:80]}") from e


def load_api_key(zs: ZingSettings, run: Callable[..., Any] = subprocess.run,
                 platform: str = sys.platform, which: Callable[[str], str | None] = shutil.which) -> str:
    """API キーを読む。環境変数 → macOS のキーチェーンの順。どちらにも無ければ ZingError。"""
    key = os.environ.get(zs.api_key_env, "").strip()
    if key:
        return key
    if platform == "darwin" and zs.keychain_service and which("security"):
        done = run(["security", "find-generic-password", "-s", zs.keychain_service, "-w"],
                   capture_output=True, text=True, timeout=10)
        key = (done.stdout or "").strip()
        if done.returncode == 0 and key:
            return key
    raise ZingError(
        f"API キーが見つかりません。キーチェーン（サービス名 {zs.keychain_service}）か、"
        f"環境変数 {zs.api_key_env} に入れてください（docs/zingularity-mac.md）"
    )


def _decode_body(content_type: str, body: bytes) -> dict[str, Any]:
    """JSON の本文か、SSE（text/event-stream）の data 行から、JSON-RPC の答えを取り出す。"""
    text = body.decode("utf-8", errors="replace")
    if "text/event-stream" in content_type:
        last: dict[str, Any] | None = None
        for line in text.splitlines():
            if line.startswith("data:"):
                try:
                    item = json.loads(line[5:].strip())
                except ValueError:
                    continue
                if isinstance(item, dict) and ("result" in item or "error" in item):
                    last = item
        if last is None:
            raise ZingError("MCP の答え（event-stream）に結果がありません")
        return last
    try:
        data = json.loads(text)
    except ValueError as e:
        raise ZingError(f"MCP の答えが JSON ではありません: {text[:80]}") from e
    if not isinstance(data, dict):
        raise ZingError("MCP の答えの形が違います")
    return data


class ZingClient:
    """Zingularity の MCP クライアント（標準ライブラリだけ）。"""

    def __init__(self, zs: ZingSettings, api_key: str, opener: Any = None, timeout: float = TIMEOUT_SECONDS) -> None:
        self.base_url = zs.base_url.rstrip("/")
        self._key = api_key
        self._opener = opener or urllib.request.build_opener()
        self.timeout = timeout
        self._next_id = 0
        self._initialized = False

    def __repr__(self) -> str:  # キーを表示しない
        return f"ZingClient({self.base_url})"

    # ---- 読み取り（認証なしの REST） ----

    def get_changes(self) -> dict[str, Any]:
        """お知らせ（変更履歴）。``{"api_version", "changes": [{"version", "date", "summary"}]}``。"""
        req = urllib.request.Request(f"{self.base_url}/api/v1/changes",
                                     headers={"Accept": "application/json", "User-Agent": USER_AGENT})
        status, _, body = self._open(req)
        if status != 200:
            raise ZingError(f"お知らせを読めませんでした（HTTP {status}）")
        data = _decode_body("application/json", body)
        if "api_version" not in data or not isinstance(data.get("changes"), list):
            raise ZingError("お知らせの形が違います")
        return data

    # ---- MCP ----

    def read(self, name: str, arguments: dict[str, Any] | None = None) -> ToolAnswer:
        """読む道具を呼ぶ。"""
        if name not in READ_TOOLS:
            raise ZingError(f"{name} は巡回で使えない道具です")
        return self._call_tool(name, arguments or {})

    def write(self, name: str, arguments: dict[str, Any]) -> ToolAnswer:
        """送る道具を呼ぶ（持ち主が送ると決めたときだけ）。やり直しはしない（二重に出さないため）。"""
        if name not in WRITE_TOOLS:
            raise ZingError(f"{name} は使えない道具です")
        return self._call_tool(name, arguments)

    def _call_tool(self, name: str, arguments: dict[str, Any]) -> ToolAnswer:
        self._initialize()
        result = self._rpc("tools/call", {"name": name, "arguments": arguments})
        content = result.get("content") or []
        text = "\n".join(str(c.get("text", "")) for c in content if isinstance(c, dict) and c.get("type") == "text")
        return ToolAnswer(text=text, is_error=bool(result.get("isError")))

    def _initialize(self) -> None:
        if self._initialized:
            return
        self._rpc("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": USER_AGENT, "version": "0.0.1"},
        })
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self._initialized = True

    def _rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._next_id += 1
        data = self._post({"jsonrpc": "2.0", "id": self._next_id, "method": method, "params": params})
        if data is None:
            raise ZingError(f"{method} の答えが空です")
        if "error" in data:
            err = data["error"] or {}
            raise ZingError(f"{method} が断られました: {err.get('message', err)}")
        result = data.get("result")
        if not isinstance(result, dict):
            raise ZingError(f"{method} の答えに result がありません")
        return result

    def _post(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {self._key}",
            "User-Agent": USER_AGENT,
        }
        if self._initialized or payload.get("method") == "notifications/initialized":
            headers["MCP-Protocol-Version"] = PROTOCOL_VERSION
        req = urllib.request.Request(f"{self.base_url}/mcp", data=json.dumps(payload).encode("utf-8"),
                                     headers=headers, method="POST")
        status, content_type, body = self._open(req)
        if status == 401:
            raise ZingError("Zingularity に断られました（API キーが違うか、取り消されています）")
        if status == 202 or (status == 200 and not body.strip()):
            return None
        if status >= 400:
            raise ZingError(f"Zingularity のエラー（HTTP {status}）")
        return _decode_body(content_type, body)

    def _open(self, req: urllib.request.Request) -> tuple[int, str, bytes]:
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers.get("Content-Type", "") if e.headers else "", e.read() or b""
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            reason = getattr(e, "reason", e)
            raise ZingError(f"Zingularity につながりません（{reason}）") from None

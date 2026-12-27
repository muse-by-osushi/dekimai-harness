"""呼び出し器のテスト。本物のモデルの代わりに、手元に偽の OpenAI 互換サーバーを立てる。"""

import json
import socket
import threading
import time
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from dekimai.caller import CallerError, ChatCaller, ThinkSplitter
from dekimai.config import load_model_config
from dekimai.guard.stop import StopReason

REPO = Path(__file__).resolve().parent.parent


def chunk(content=None, reasoning=None, finish=None, tool_calls=None):
    delta = {}
    if content is not None:
        delta["content"] = content
    if reasoning is not None:
        delta["reasoning"] = reasoning
    if tool_calls is not None:
        delta["tool_calls"] = tool_calls
    return {"object": "chat.completion.chunk", "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


USAGE = {"object": "chat.completion.chunk", "choices": [],
         "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17}}


class FakeServer:
    """台本どおりに返す偽サーバー。1 回の POST ごとに台本を 1 つ使う。

    台本の形:
    - ("stream", [イベント, ...], 1 件ごとの待ち秒数)  イベントは dict か生の文字列
    - ("status", ステータス, 本文)
    - ("hang", 秒数)  ヘッダーを返さずに待つ
    """

    def __init__(self, scripts):
        self.scripts = list(scripts)
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                outer.requests.append({"path": self.path, "json": json.loads(body), "headers": dict(self.headers)})
                script = outer.scripts.pop(0)
                try:
                    if script[0] == "status":
                        data = script[2].encode("utf-8")
                        self.send_response(script[1])
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                    elif script[0] == "hang":
                        time.sleep(script[1])
                    else:
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        self.end_headers()
                        for ev in script[1]:
                            line = ev if isinstance(ev, str) else "data: " + json.dumps(ev, ensure_ascii=False)
                            self.wfile.write((line + "\n\n").encode("utf-8"))
                            self.wfile.flush()
                            if script[2]:
                                time.sleep(script[2])
                except (BrokenPipeError, ConnectionResetError):
                    pass  # 呼び出し器が打ち切って接続を閉じた

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.httpd.block_on_close = False
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)

    @property
    def endpoint(self):
        return f"http://127.0.0.1:{self.httpd.server_address[1]}/v1/"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


def qwen(**over):
    base = load_model_config(REPO / "models" / "qwen3.5-4b.toml")
    return replace(base, retry_backoff_seconds=0.0, **over)


def call(server, config=None, mode="madoguchi", **kw):
    config = replace(config or qwen(), endpoint=server.endpoint)
    return ChatCaller(config, sleep=lambda s: None).chat([{"role": "user", "content": "こんにちは"}], mode, **kw)


class NormalReplyTest(unittest.TestCase):
    def test_streams_text_usage_and_payload(self):
        events = [chunk("日曜日"), chunk("です [m3]。"), chunk(finish="stop"), USAGE, "data: [DONE]"]
        with FakeServer([("stream", events, 0)]) as s:
            r = call(s)
        self.assertEqual(r.text, "日曜日です [m3]。")
        self.assertEqual(r.finish_reason, "stop")
        self.assertIsNone(r.stopped_by)
        self.assertEqual(r.usage["completion_tokens"], 5)
        self.assertEqual(r.attempts, 1)
        req = s.requests[0]
        self.assertEqual(req["path"], "/v1/chat/completions")
        self.assertEqual(req["json"]["model"], "qwen3.5:4b")
        self.assertEqual(req["json"]["reasoning_effort"], "none")
        self.assertEqual(req["json"]["max_tokens"], 300)
        self.assertTrue(req["json"]["stream"])
        self.assertEqual(req["json"]["stream_options"], {"include_usage": True})
        self.assertNotIn("keep_alive", req["json"])
        self.assertNotIn("Authorization", req["headers"])

    def test_endpoint_without_trailing_slash(self):
        with FakeServer([("stream", [chunk("はい"), "data: [DONE]"], 0)]) as s:
            config = replace(qwen(), endpoint=s.endpoint.rstrip("/"))
            r = ChatCaller(config).chat([{"role": "user", "content": "x"}], "madoguchi")
        self.assertEqual(r.text, "はい")
        self.assertEqual(s.requests[0]["path"], "/v1/chat/completions")

    def test_token_limit(self):
        with FakeServer([("stream", [chunk("途中まで"), chunk(finish="length"), "data: [DONE]"], 0)]) as s:
            r = call(s)
        self.assertTrue(r.hit_token_limit)
        self.assertIsNone(r.stopped_by)

    def test_api_key_from_env(self):
        import os

        os.environ["DEKIMAI_TEST_KEY"] = "secret-for-test"
        try:
            with FakeServer([("stream", [chunk("はい"), "data: [DONE]"], 0)]) as s:
                call(s, qwen(api_key_env="DEKIMAI_TEST_KEY"))
        finally:
            del os.environ["DEKIMAI_TEST_KEY"]
        self.assertEqual(s.requests[0]["headers"]["Authorization"], "Bearer secret-for-test")

    def test_native_tool_calls_are_joined(self):
        parts1 = [{"index": 0, "id": "c1", "type": "function", "function": {"name": "now", "arguments": "{\"tz\""}}]
        parts2 = [{"index": 0, "function": {"arguments": ": \"Asia/Tokyo\"}"}}]
        events = [chunk(tool_calls=parts1), chunk(tool_calls=parts2), chunk(finish="tool_calls"), "data: [DONE]"]
        glimmer = replace(load_model_config(REPO / "models" / "muse-glimmer-30b.toml"), retry_backoff_seconds=0.0)
        with FakeServer([("stream", events, 0)]) as s:
            r = call(s, glimmer, tools=[{"type": "function", "function": {"name": "now"}}])
        self.assertEqual(r.finish_reason, "tool_calls")
        self.assertEqual(r.tool_calls[0]["function"]["name"], "now")
        self.assertEqual(json.loads(r.tool_calls[0]["function"]["arguments"]), {"tz": "Asia/Tokyo"})
        self.assertIn("tools", s.requests[0]["json"])


class ThinkingTest(unittest.TestCase):
    def test_reasoning_field_stops_by_default(self):
        events = [chunk(reasoning="Let me think"), chunk("答え"), "data: [DONE]"]
        with FakeServer([("stream", events, 0)]) as s:
            r = call(s)
        self.assertEqual(r.stopped_by, StopReason.THINKING)
        self.assertEqual(r.text, "")
        self.assertIsNone(r.finish_reason)

    def test_reasoning_discarded_when_configured(self):
        events = [chunk(reasoning="Let me think."), chunk("火曜日です。"), chunk(finish="stop"), "data: [DONE]"]
        with FakeServer([("stream", events, 0)]) as s:
            r = call(s, qwen(on_thinking="discard"))
        self.assertIsNone(r.stopped_by)
        self.assertEqual(r.text, "火曜日です。")
        self.assertEqual(r.thinking_chars, len("Let me think."))

    def test_inline_think_tags_split_across_chunks(self):
        events = [chunk("<thi"), chunk("nk>考え中</th"), chunk("ink>水曜日"), chunk("です。"), "data: [DONE]"]
        with FakeServer([("stream", events, 0)]) as s:
            r = call(s, qwen(on_thinking="discard"))
        self.assertEqual(r.text, "水曜日です。")
        self.assertEqual(r.thinking_chars, 3)

    def test_empty_think_tags_are_ignored(self):
        events = [chunk("<think>\n\n</think>\n\n"), chunk("木曜日です。"), "data: [DONE]"]
        with FakeServer([("stream", events, 0)]) as s:
            r = call(s)  # on_thinking = stop でも、空の思考では止めない
        self.assertIsNone(r.stopped_by)
        self.assertEqual(r.text, "木曜日です。")

    def test_discarded_thinking_has_a_ceiling(self):
        events = [chunk(reasoning="Wait. " * 50), chunk("答え"), "data: [DONE]"]
        with FakeServer([("stream", events, 0)]) as s:
            r = call(s, qwen(on_thinking="discard", max_thinking_chars=100))
        self.assertEqual(r.stopped_by, StopReason.THINKING)

    def test_only_thinking_and_no_answer(self):
        events = [chunk("<think>ずっと考える"), chunk(finish="stop"), "data: [DONE]"]
        with FakeServer([("stream", events, 0)]) as s:
            r = call(s, qwen(on_thinking="discard"))
        self.assertEqual(r.stopped_by, StopReason.THINKING)
        self.assertEqual(r.text, "")


class StopGuardInCallerTest(unittest.TestCase):
    def test_runaway_wait_is_cut(self):
        events = [chunk("Wait, ")] * 30 + ["data: [DONE]"]
        with FakeServer([("stream", events, 0)]) as s:
            r = call(s, qwen(expect_japanese=False))
        self.assertEqual(r.stopped_by, StopReason.REPEATED_WORD)
        self.assertLess(len(r.text), 100)

    def test_code_reply_arrives_whole_and_english_reply_is_cut(self):
        code = ("関数を書きました。\n\n```python\ndef check_passing_score(score):\n    if score >= 60:\n        return True\n    return False\n\n"
                "print(check_passing_score(75))\nprint(check_passing_score(40))\nprint(check_passing_score(60))\n```\n\n"
                "60 点以上かどうかを調べる関数です。75 点は True、40 点は False になります。")
        english = "".join(f"The answer to question {i} depends on the number of people in the city. " for i in range(10))
        for text, reason in ((code, None), (english, StopReason.WRONG_LANGUAGE)):
            events = [chunk(text[i:i + 5]) for i in range(0, len(text), 5)] + [chunk(finish="stop"), "data: [DONE]"]
            with FakeServer([("stream", events, 0)]) as s:
                r = call(s, qwen())
            self.assertEqual(r.stopped_by, reason)
            self.assertEqual(r.text == text, reason is None)

    def test_max_chars_from_tokens(self):
        config = qwen(max_tokens={"madoguchi": 10, "sagyo": 10}, chars_per_token=2.0)  # 20 字まで
        events = [chunk("あいうえお")] * 10 + ["data: [DONE]"]
        with FakeServer([("stream", events, 0)]) as s:
            r = call(s, config)
        self.assertEqual(r.stopped_by, StopReason.MAX_CHARS)

    def test_max_seconds(self):
        config = qwen(max_seconds={"madoguchi": 0.3, "sagyo": 0.3})
        events = [chunk("あ")] * 20 + ["data: [DONE]"]
        with FakeServer([("stream", events, 0.05)]) as s:
            r = call(s, config)
        self.assertEqual(r.stopped_by, StopReason.MAX_SECONDS)


class ErrorTest(unittest.TestCase):
    def test_model_not_found_is_not_retried(self):
        body = json.dumps({"error": {"message": 'model "qwen3.5:4b" not found', "type": "not_found_error"}})
        with FakeServer([("status", 404, body)]) as s:
            with self.assertRaises(CallerError) as cm:
                call(s)
        self.assertEqual(cm.exception.status, 404)
        self.assertIn("ollama pull qwen3.5:4b", str(cm.exception))
        self.assertEqual(len(s.requests), 1)

    def test_bad_request_string_error(self):
        with FakeServer([("status", 400, json.dumps({"error": "invalid reasoning_effort"}))]) as s:
            with self.assertRaises(CallerError) as cm:
                call(s)
        self.assertIn("invalid reasoning_effort", str(cm.exception))
        self.assertFalse(cm.exception.retryable)

    def test_server_error_then_success(self):
        scripts = [("status", 503, "{}"), ("stream", [chunk("はい"), "data: [DONE]"], 0)]
        with FakeServer(scripts) as s:
            r = call(s)
        self.assertEqual(r.text, "はい")
        self.assertEqual(r.attempts, 2)

    def test_retries_run_out(self):
        with FakeServer([("status", 500, "{}")] * 3) as s:
            with self.assertRaises(CallerError) as cm:
                call(s)
        self.assertEqual(len(s.requests), 3)  # 1 回 + やり直し 2 回
        self.assertIn("3 回試しました", str(cm.exception))

    def test_error_in_stream(self):
        scripts = [("stream", [chunk("途"), {"error": {"message": "model runner crashed"}}], 0),
                   ("stream", [chunk("はい"), "data: [DONE]"], 0)]
        with FakeServer(scripts) as s:
            r = call(s)
        self.assertEqual(r.text, "はい")
        self.assertEqual(r.attempts, 2)

    def test_load_timeout(self):
        with FakeServer([("hang", 1.0)]) as s:
            with self.assertRaises(CallerError) as cm:
                call(s, qwen(load_timeout_seconds=0.2, retries=0))
        self.assertEqual(cm.exception.kind, "timeout")

    def test_cannot_connect(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()  # 誰も待っていないポート
        config = qwen(endpoint=f"http://127.0.0.1:{port}/v1/", retries=1)
        slept = []
        with self.assertRaises(CallerError) as cm:
            ChatCaller(config, sleep=slept.append).chat([{"role": "user", "content": "x"}], "madoguchi")
        self.assertEqual(cm.exception.kind, "connect")
        self.assertIn("Ollama が起動しているか", str(cm.exception))
        self.assertEqual(len(slept), 1)

    def test_broken_json(self):
        with FakeServer([("stream", ["data: {broken"], 0)]) as s:
            with self.assertRaises(CallerError) as cm:
                call(s)
        self.assertEqual(cm.exception.kind, "bad_response")


class ThinkSplitterTest(unittest.TestCase):
    def test_char_by_char(self):
        sp = ThinkSplitter()
        answer, thinking = "", ""
        for ch in "前<think>中身</think>後<":
            a, t = sp.feed(ch)
            answer += a
            thinking += t
        a, t = sp.flush()
        self.assertEqual((answer + a, thinking + t), ("前後<", "中身"))


if __name__ == "__main__":
    unittest.main()

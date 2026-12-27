# Mac で呼び出し器を試す

8GB の Mac で、Ollama の `qwen3.5:4b` に呼び出し器から 1 回話しかけるまでの手順です。
今動いている暫定版の watcher はそのままで試せます（同じ Ollama に別の口から話しかけるだけです）。

確かめた資料（2026-12-21）:
[OpenAI 互換 API](https://docs.ollama.com/api/openai-compatibility)、
[チャットの返事の形](https://docs.ollama.com/api/openai-chat-completions)、
[文脈の長さ](https://docs.ollama.com/context-length)、[FAQ](https://docs.ollama.com/faq)

## 1. 準備を確かめる

```sh
python3 --version      # 3.11 以上が要る（設定の読み込みに tomllib を使うため）
ollama --version
ollama list            # qwen3.5:4b があるか
```

`qwen3.5:4b` が無ければ取得します。

```sh
ollama pull qwen3.5:4b
```

## 2. Ollama の口に直接聞いてみる

まず呼び出し器を通さずに、OpenAI 互換の口（`/v1/chat/completions`）が返事をするかを見ます。

```sh
curl http://localhost:11434/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "qwen3.5:4b",
    "messages": [{"role": "user", "content": "こんにちは。一言で返事してください。"}],
    "reasoning_effort": "none",
    "max_tokens": 100
  }'
```

返ってきた JSON の `choices[0].message.content` に返事が入ります。
`message.reasoning` に長い文章が入っていたら、`reasoning_effort: "none"` で思考が止まっていません。

## 3. 呼び出し器から 1 回話す

リポジトリのフォルダで実行します。`dekimai init-data` をしていなくても動きます。

```sh
python3 -m dekimai ask "こんにちは"
```

返事の後ろに、かかった時間・トークン数・打ち切りの有無が出ます（下の数字は例）。

```text
qwen3.5:4b @ http://localhost:11434/v1/ に聞いています…
こんにちは。デキマイです。
（4.2 秒、入力 120 / 出力 12 トークン）
```

ほかの聞き方:

```sh
python3 -m dekimai ask --mode sagyo "今日の予定を3つの手順に分けて"   # 作業モードの上限で
python3 -m dekimai ask --no-system "日本の人口は？"                   # 決まり（prompts/）を渡さずに
python3 -m dekimai ask --model models/qwen3.5-4b.toml "こんにちは"     # モデル設定を指定して
```

## 4. 出たときの見方

| 表示 | 意味と対処 |
|---|---|
| `つながりません … Ollama が起動しているか` | Ollama のアプリか `ollama serve` が動いていない |
| `モデル qwen3.5:4b が見つかりません` | `ollama pull qwen3.5:4b`。名前が違うならモデル設定の `model` を直す |
| `… 秒待ってもモデルから返事がありません` | モデルの読み込みが遅いか、メモリが足りない。`load_timeout_seconds` を延ばすか、ほかのアプリを閉じる |
| `打ち切り: thinking` | 思考が出てきた。`reasoning_effort` が効いていない合図。モデル設定で `on_thinking = "discard"` にすると、思考を捨てて答えを待つ |
| `思考 ○○ 字` | 捨てた思考の字数（discard のとき）。0 が理想 |
| `打ち切り: repeated_word` など | 長さ・時間・繰り返しの見張りで止めた。暫定版の「Wait」の暴走と同じ止め方 |
| `打ち切り: wrong_language` | コードを除いた文が 200 字以上あり、英字が 6 割を超えた。日本語で答えるはずの返事が、英語になっている |
| `出力の上限で切れました` | `max_tokens` に届いた |

## 5. 文脈の長さと常駐時間（任意）

OpenAI 互換の口からは、文脈の長さ（`num_ctx`）と常駐時間（`keep_alive`）を送れません。
どちらも Ollama 側で決めます。**今の watcher にも同じように効く**ので、変えるかは様子を見て決めてください。

- 文脈の長さ: Ollama は VRAM が 24GiB 未満だと既定で 4k です。モデル設定の `context_limit` も 4096 にしてあり、文脈組み立てはその 7 割に収めます。8k にするなら、Ollama を 8192 にしてから、モデル設定の `context_limit` も 8192 にします。
- 常駐時間: 既定は 5 分で、それを過ぎるとモデルが下ろされ、次の手紙で読み込み直しになります。モデル設定の `keep_alive = "2h"` は目安の値です。

Ollama をアプリとして動かしている場合は、`launchctl` で入れてから Ollama のアプリを再起動します。

```sh
launchctl setenv OLLAMA_CONTEXT_LENGTH 8192
launchctl setenv OLLAMA_KEEP_ALIVE 2h
```

文脈の長さは Ollama のアプリの設定のスライダーでも変えられます。
効いているかは、1 回話しかけた後に `ollama ps` の CONTEXT 列で確かめます。

## 6. 次にやること

- メモを入れて話す（[memo-mac.md](memo-mac.md)）
- 評価セットを回す（`eval/run_eval.py`。採点の中身はまだ空）
- `response_format` の json_schema が qwen3.5 に効くかを確かめる

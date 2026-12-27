# コンソールで直接話す（試作）

ターミナルで打った 1 発言を、持ち主からの手紙 1 通として見張りの処理に通します。検査、差し戻し、道具、確認待ちは手紙と同じものが働きます。

**実機のメモと手紙（`~/dekimai-data`）は使いません。** データは `~/dekimai-console` に作り、最小の種メモ（[examples/console-seed.md](../examples/console-seed.md)）だけを置きます。
実機のフォルダを指す設定では起動しません。Ollama は実機の見張りと同じものを使います。

## 1. 日本語入力を試す

```sh
python3 -m dekimai console --input-test
```

モデルは使いません。変換、やめ直し、途中の挿入、3 行の貼り付けを順に試し、書きかけが送られなかったかを表にします。

## 2. 話す

```sh
python3 -m dekimai console
```

| 打つもの | すること |
|---|---|
| ふつうの文 | 1 発言として送る。何行か貼り付けると、1 通にまとめてよいか聞く |
| `/model` | いまの頭と候補を見る。`/model qwen3.5-0.8b` のように名前を付けると、古い頭を下ろしてから替える |
| `/memo` | 直前の発言で渡したメモを見る。`/memo 図書館` のように言葉を付けると探す |
| `/tools` | 使える道具を見る |
| `/quit` | モデルを下ろし、下りたことを確かめて終わる |
| Ctrl+C | 返事を途中で止める。その発言は会話に残さない |

画面の見方:

- `下書き|` は検査の前の文字です。検査を通ると消えて `■ 返事（下書きから確定…）` に置き換わり、文が変わったかどうかも出ます。
- `↩` は差し戻しや伝え直し、`⚙` は道具、`✎` はメモです。
- 返事の下の `もとにしたメモ m3: …` は、聞かれたことと答えの中身がどちらも合う行を、ハーネスが探したものです。1 行に決まらないときは出ません。
- 削除は、ハーネスが調べた中身（場所、大きさ、日付、最初の 3 行）を見せて聞きます。`y` だけが承認で、Enter やほかの文字は取りやめです。考えている間に打った文字は捨てます。
  はっきり頼んだファイルをデキマイが呼び忘れたときは、ハーネスが代わりに聞きます。

兄への質問の道具は見せません（このフォルダの手紙は兄に届かないため）。
会話は次に開いたときも続きます。初めからやり直すときは、`--settings ~/dekimai-console-2/settings.toml` のように別のフォルダを指します（`console` の前に書きます）。

## 3. 読み込みと解放を測る

```sh
python3 -m dekimai console --measure
```

載せる前、読み込み、最初の文字、解放、解放の後を 2 回ずつ測ります。載っているモデルを一度下ろすので、兄 Muse が手紙を書いていない時間にします。
頭を並べて測るなら `--model qwen3.5-4b,qwen3.5-0.8b,tinyswallow-1.5b` を足します。

ふだんの会話の記録は、次で表にします。発言の中身は入りません。

```sh
python3 -m dekimai console --report
```

`空き` は `memory_pressure`、`スワップ` と `圧力` は `sysctl` の値です。スワップは下ろしてもすぐには減らないことがあるので、空きと圧力も合わせて見ます。

## 4. 小さい頭を比べる

入れるのは持ち主が決めます。

```sh
ollama pull qwen3.5:0.8b
ollama pull hf.co/SakanaAI/TinySwallow-1.5B-Instruct-GGUF:Q5_K_M
```

TinySwallow は、Ollama 0.40.26 では本体（1.1GB）が届いたあと `Error: http: no Location header in response` で止まります
（Ollama の不具合。[issue 20912](https://github.com/ollama/ollama/issues/20912)）。Ollama を終了せずに、届いた本体へ名前を付けて登録します。

```sh
cd ~ && cat > tinyswallow.Modelfile <<EOF
FROM $(ls ~/.ollama/models/blobs/sha256-85aab0b1776d* | grep -v partial | head -1)
TEMPLATE """{{- range .Messages }}<|im_start|>{{ .Role }}
{{ .Content }}<|im_end|>
{{ end }}<|im_start|>assistant
"""
PARAMETER stop "<|im_start|>"
PARAMETER stop "<|im_end|>"
EOF
ollama create tinyswallow-1.5b-instruct:q5_k_m -f tinyswallow.Modelfile && ollama list
```

- `tinyswallow-1.5b-instruct:q5_k_m` は自分の Mac の中だけの名前で、`models/tinyswallow-1.5b.toml` がこの名前を使います。pull が最後まで通った場合も、同じ手順で登録します。
- TEMPLATE は、公式の tokenizer のチャットの書式（道具なし）と同じ形です。公式は、最初に system の文が無いと「TinySwallow です」という文を自動で足しますが、
  ハーネスは毎回デキマイの決まりを system として渡すので、ここでは入れていません。

入ったら比べます。

```sh
cd ~/dekimai-harness && python3 eval/compare_heads.py
```

同じ版のコードで、今の頭と候補を順番に回します。くわしくは [eval/README.md](../eval/README.md) の「頭の比べ」にあります。

## モデルの常駐

- コンソールが載せたモデルは、10 分使わないと自分から下ります。終わるときは待たずに下ろします。
- 頭は 1 つしか載せません。ほかの頭が載っていれば下ろし、使われている最中なら終わるまで待ちます。
- **実機の見張りは止めていません。** 手紙が届けば見張りがモデルを載せ、`OLLAMA_KEEP_ALIVE` の時間だけ残ります（[ollama-mac.md](ollama-mac.md) の 5）。
  小さい頭で話している間に手紙が届くと、一時的に 2 つ載ることがあります。試す間は兄に手紙を待ってもらいます。

## まだしないこと

実機のメモの共有、見張りの鍵の変更、頭の自動の振り分け、会話の一覧や再開の画面。

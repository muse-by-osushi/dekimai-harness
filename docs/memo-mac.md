# Mac でメモを入れて話す

新しいハーネスの「文脈の組み立て」と「メモの選び方」を、8GB の Mac で試す手順です。
今動いている暫定版の watcher はそのままで試せます（同じ Ollama に別の口から話しかけるだけで、今のメモも書き換えません）。

呼び出し器の準備（Ollama と `qwen3.5:4b`）は [ollama-mac.md](ollama-mac.md) の 1〜3 を先に済ませてください。

## 1. 最新にしてテストを回す

```sh
cd dekimai-harness
git pull
python3 -m unittest discover -s tests -t .
```

## 2. どのメモが渡るかを見る（モデルは呼ばない）

`dekimai memo` は、その手紙のときにデキマイへ渡すメモの行と、文脈の見積もりを表示します。
例のメモ（[examples/memo.example.md](../examples/memo.example.md)、名前と予定は架空）で試します。

```sh
python3 -m dekimai memo --memo examples/memo.example.md "ソウタさんと映画を見るのはいつ？"
```

```text
メモ: examples/memo.example.md（読むだけ）（7 行中 7 行を渡す）
    m1 [常駐] わたしの名前はデキマイ。…
    …
    m6 [普通] 約束: ソウタさんと映画を見る（いつ: 2027-01-10）
    m7 [一時] 今週は手紙の返事を短めにする
文脈の見積もり: 約 769 トークン / 予算 2867（qwen3.5-4b、sagyo）
```

- `m6` の数字はメモの行番号です。デキマイには見せません。どの行に基づく答えかを、ハーネスが記録するときに使います。
- 行が少ないうちは全部渡ります。行が増えて予算に入りきらなくなると、常駐（`[!]`）→ 手紙と重なる行 → 新しい行 → 一時（`[~]`）の順に選ばれます。
- 「さん」のように多くの行にある 2 文字組は軽く、「映画」のように 1 行にしか無い組は重く数えます。

## 3. メモを入れて話す

`dekimai talk` は、メモを選んで文脈を組み立て、モデルを 1 回呼び、返事と、もとにしたメモの行を表示します。既定は作業モードです。

```sh
python3 -m dekimai talk --memo examples/memo.example.md "ソウタさんと映画を見るのはいつ？"
```

うまくいくと、こう出ます（返事の言い回しと数字は例）。

```text
1月10日です。
（5.8 秒、入力 600 / 出力 12 トークン）
もとにしたメモ: m6 約束: ソウタさんと映画を見る（いつ: 2027-01-10）
```

ほかの聞き方:

```sh
# メモに無いことを聞く（「分からない」と言えるか）
python3 -m dekimai talk --memo examples/memo.example.md "ハルカさんの誕生日はいつ？"

# 窓口モード（すぐ短く受付の返事）で
python3 -m dekimai talk --mode madoguchi --memo examples/memo.example.md "今週の予定を教えて"

# 持ち主からの手紙として
python3 -m dekimai talk --from owner --memo examples/memo.example.md "図書館は何曜日が休み？"

# モデルに渡す文脈を全部見る
python3 -m dekimai talk --show-context --memo examples/memo.example.md "こんにちは"
```

`talk` は返事を表示するだけです。`READ:` の行が出てもページは取りに行かず、`TOOL:` の行が出ても道具は実行しません（どちらも表示だけ）。

## 4. 今のメモで試す

暫定版の watcher の memo.md を `--memo` で渡すと、そのメモで話せます。読むだけで、書き換えません。

```sh
python3 -m dekimai memo --memo <今の memo.md の場所> "最近の予定は？"
python3 -m dekimai talk --memo <今の memo.md の場所> "最近の予定は？"
```

どの行を常駐（`[!]`）にするかを試すときは、コピーに印を付けて比べます。元のファイルはそのままにします。

```sh
cp <今の memo.md の場所> /tmp/memo-try.md
# /tmp/memo-try.md の名前や兄との関係の行の頭に「[!] 」を付ける
python3 -m dekimai memo --memo /tmp/memo-try.md "あなたの名前は？"
```

常駐は 12 行・800 字までで、超えた分は古い（上の）行から落ちます。

## 5. 新しいハーネスのメモに書かせる（任意）

`--save-memo` を付けると、返事の `MEMO:` の行を検査して、データフォルダの memo.md（既定は `~/dekimai-data/memory/memo.md`）に足します。
今の watcher のメモとは別のファイルです。

```sh
python3 -m dekimai init-data     # 初めてなら。memo.md は soul.md の常駐メモで始まる
python3 -m dekimai talk --save-memo --kind 依頼 "2027-01-10 にソウタさんと映画を見る約束をメモしておいて"
python3 -m dekimai talk "ソウタさんと映画を見るのはいつ？"
```

- `--save-memo` は `--memo` と一緒には使えません（例のファイルや今のメモを書き換えないため）。
- 検査（約束の日時、日付の形、表記、重複）に落ちた提案は保存せず、理由を表示します。

## 6. 出たときの見方

| 表示 | 意味 |
|---|---|
| `もとにしたメモ: m6 …` | 聞かれたことと答えの中身が、どちらも合う行をハーネスが見つけた |
| `もとにしたメモ: 1 行に決まりません` | 合う行が無いか、2 行以上ある。メモに無いことを言い切っていないかを目で確かめる |
| `修復: fullwidth_quotes` | `MEMO:` などの行の全角引用符を直して読んだ |
| `修復: named_calls` | `read_file: a.md` や `{"action": "read_file", …}` と書かれた呼び出しを `TOOL:` の行に直した |
| `修復: file_reads` | `READ: https://a.md` と書かれた作業フォルダのファイルを、`read_file` の `TOOL:` の行に直した |
| `読めなかった行: MEMO: …` | 修復しても読めなかった行（形式崩れ） |
| `表記: …` | 日本語に無い漢字が混ざった |
| `文脈に入りきりません` | 決まりごと・常駐メモ・手紙だけで予算を超えた。常駐の行を減らすか、手紙を短くする |

## 7. 文脈の長さ（4k と 8k）

8GB の Mac の Ollama は、既定で文脈が 4k（4096 トークン）です。モデル設定（`models/qwen3.5-4b.toml`）の
`context_limit` もこれに合わせて 4096 にしてあり、入力はその 7 割（約 2,867 トークン）に収めます。
`dekimai memo` の「予算」はこの数字です。

Ollama を 8k にした場合（[ollama-mac.md](ollama-mac.md) の 5）は、モデル設定の `context_limit` も 8192 にします。
予算が約 5,734 トークンに増え、渡せるメモの行とページの本文が増えます。
今の watcher にも効くので、変えるかは様子を見て決めてください。

4k のときは、ページを読んだ回の本文が 4,000 字すべては入らず、作業モードでは約 2,000 字（常駐メモが多いとそれより短く）で切れます（「途中で切っています」と書き添えます）。

## 8. 評価セットの文脈を確かめる

評価セットの手紙ごとに新しいハーネスの文脈を組み立て、予算に収まるかを確かめます（モデルは呼びません）。

```sh
python3 eval/run_eval.py --context-only
```

採点そのもの（新しい版と今の版を同じ問題で比べる）は、見張りの処理ができてから回します（[eval/README.md](../eval/README.md)）。

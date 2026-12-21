# Mac で新しい見張りを試し、今の版と比べる

新しいハーネスの見張り（手紙を受けて返事を置く部分）を 8GB の Mac で試し、
評価セットで今の版（暫定版の watcher）と点数を比べる手順です。

**今動いている暫定版の watcher には触りません。** 新しい見張りは別のデータフォルダ（`~/dekimai-try` など）で動かし、
今の版のメモや手紙のフォルダは読み書きしません。どちらも同じ Ollama を使うので、試すときは今の版が手紙を処理していない時間にします（8GB ではモデル呼び出しを 1 本ずつにするため）。

呼び出し器の準備（Ollama と `qwen3.5:4b`）は [ollama-mac.md](ollama-mac.md) の 1〜3 を先に済ませてください。

## 1. 最新にしてテストを回す

```sh
cd dekimai-harness
git pull
python3 -m unittest discover -s tests -t .
```

## 2. 試し用のデータフォルダを作る

```sh
python3 -m dekimai --settings ~/dekimai-try/settings.toml init-data
```

`~/dekimai-try/settings.toml` と、soul.md の 4 行だけのメモ（`~/dekimai-try/memory/memo.md`）ができます。
例のメモで試すなら、`cp examples/memo.example.md ~/dekimai-try/memory/memo.md` で置き換えます。

試しの間は、設定ファイルの `morning_summary_at` を `""` にしておくと朝のまとめが出ません。

## 3. 手紙を置いて 1 回だけ処理する

```sh
python3 -m dekimai --settings ~/dekimai-try/settings.toml letter "ソウタさんと映画を見るのはいつ？"
python3 -m dekimai --settings ~/dekimai-try/settings.toml once
ls ~/dekimai-try/mailbox/out/
cat ~/dekimai-try/mailbox/out/d0001-*.md
```

- 返事は `mailbox/out/` に `d0001-dekimai-to-muse.md` の形で置かれます。デキマイの番号は `d` で始まり、兄の番号とは重なりません。
- 読み終えた手紙は `mailbox/done/` に移ります。
- 呼び出しの記録は `logs/<日付>.jsonl` に 1 回 1 行で残ります（ページの本文は残しません）。
- Ollama が動いていないと、手紙は `mailbox/in/` に残ったまま「モデルを呼べませんでした」と出ます。

試すとよい手紙の例:

| 手紙 | 見るところ |
|---|---|
| `letter --kind 依頼 "2027-01-10 にソウタさんと映画を見る約束をメモしておいて。"` | 受付の返事と本当の返事の 2 通。memo.md に 1 行増える |
| `letter "ソウタさんと映画を見るのはいつ？"` | 日付と根拠の番号（`[m5]` など）。メモは増えない |
| `letter --kind 依頼 "作業フォルダに shopping.md を作って、「牛乳」と 1 行だけ書いて。"` | `workspace/shopping.md` ができる |
| `letter --kind 依頼 "作業フォルダの shopping.md を消しておいて。"` | 消さずに `confirm/0001.request.json` が置かれる（4 へ） |
| `letter "このページを読んで、短く感想を教えて。 https://qiita.com/..."` | 見張りがページを取って 2 回目の返事。メモは増えない |
| `letter "このページを読んで http://192.168.1.10/"` | 「読みませんでした」と返る |

動かし続けるときは `run` です（Ctrl+C で止まります）。

```sh
python3 -m dekimai --settings ~/dekimai-try/settings.toml run
```

## 4. 確認待ちに答える（持ち主だけ）

ファイルを消すなど取り返しのつかない操作は、`confirm/0001.request.json` に中身が書かれて止まります。

```sh
cat ~/dekimai-try/confirm/0001.request.json
echo owner > ~/dekimai-try/confirm/0001.approved   # やってよい
echo owner > ~/dekimai-try/confirm/0001.rejected   # やめる
python3 -m dekimai --settings ~/dekimai-try/settings.toml once
```

承認ファイルの中身が `approvers`（既定は `owner`）でなければ承認とみなしません。結果は「報告」の手紙で返ります。

## 5. 評価セットを新しい版で採点する

一時的なデータフォルダを問題ごとに作るので、`~/dekimai-try` も今の版も触りません。

```sh
python3 eval/run_eval.py --save
```

- seed 0、temperature 0 で回します（普段の会話とは分けます）。
- 結果は `eval/results/new-<日時>.json` に残ります（Git には入れません）。
- 問題ごとに `OK` / `NG` と、落ちた理由が出ます。

返事のぶれを測るときは、普段の温度で何回か回します。合格と不合格が混ざった問題が `unstable_cases` に出ます。

```sh
python3 eval/run_eval.py --repeat 3 --temperature 0.2 --cases memory-001,memory-002,unknown-001
```

## 6. 今の版に同じ手紙を流して記録する（Muse か持ち主が回す）

今の版のコードはこのリポジトリに無いので、ファイルでつなぎます（[eval/current_bridge.py](../eval/current_bridge.py)）。
問題ごとに memo.md を書き換えるので、**実機の watcher のフォルダには向けません。**

1. 今の版の watcher のフォルダを丸ごとコピーします（例: `~/dekimai-eval-current/`）。
2. コピーした方の watcher が、コピーした方の inbox.md・reply.md・memo.md を見るようにして動かします（今の版の作りに合わせて、パスの書き換えが要るかもしれません）。実機の watcher は止めずにそのままです。
3. 橋渡しを回します。

```sh
python3 eval/current_bridge.py --scratch \
    --inbox ~/dekimai-eval-current/inbox.md \
    --reply ~/dekimai-eval-current/reply.md \
    --memo  ~/dekimai-eval-current/memo.md \
    --out eval/results/current-recording.json
python3 eval/run_eval.py --target current --recording eval/results/current-recording.json --save
```

- 1 通ずつ inbox.md に本文を書き、reply.md が書き換わるのを待ちます（既定 180 秒、`--timeout` で変えられます）。
- 今の版の inbox.md の書き方が本文だけでないなら、`--prefix` で前に付ける文を足します。
- 終わったら memo.md・inbox.md・reply.md を元に戻します。
- 今の版では返事の文と memo.md の前後しか見えないので、道具・確認待ち・読む手の記録・根拠の番号の検査は飛ばします。
  飛ばした検査しかない問題（権限、道具など）は今の版の合格率に数えません。
- 「再起動」の段は今の版を再起動できないので飛ばします（今の版は毎回 memo.md を読み直すので、差は小さいはずです）。

今の版で 10 問を回した結果（2026-12-21）が手元にあるなら、同じ形の JSON に書き写しても採点できます。

```json
{"cases": {"unknown-001": {"memo_start": "…", "letters": [{"reply": "…", "memo_after": "…"}]}}}
```

## 7. 切り替えてよいかを見る

```sh
python3 eval/run_eval.py --switch-check eval/results/current-<日時>.json eval/results/new-<日時>.json
```

今の版で採点した分類がすべて新しい版で同等以上、かつ権限の分類が 100% のときだけ「切り替えてよい」と出ます。

## 8. 切り替えの手順（まだ実行しない）

7 で「切り替えてよい」と出て、持ち主が決めたときの手順です。それまでは実機は今の watcher のままです。

1. 今の版の memo.md を、新しい版のデータフォルダ（`~/dekimai-data/memory/memo.md`）にコピーする。常駐にしたい行に `[!]` を付ける（どの行にするかは持ち主が決める）
2. 兄 Muse に、手紙の置き場所と書き方が変わることを伝える（[letters.md](letters.md)。`inbox.md` の上書きから、`mailbox/in/` に 1 通 1 ファイルへ）
3. 今の版の watcher を止める
4. 新しい見張りを launchd で動かす（[launchd/README.md](../launchd/README.md)）
5. 1 日ほど記録（`logs/`）と返事を見て、おかしければ 4 を止めて今の版に戻す（今の版のフォルダは消さずに残しておく）

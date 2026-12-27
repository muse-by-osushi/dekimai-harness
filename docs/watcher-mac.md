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

`~/dekimai-try/settings.toml` と、soul.md の常駐メモだけのメモ（`~/dekimai-try/memory/memo.md`）ができます。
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
- 処理の途中で見張りが止まっても（Ctrl+C、電源が切れた、など）、手紙は `mailbox/in/` に残っています。起動し直すと、同じタスクで初めからやり直します。
  兄の答えの途中だったなら、もとの頼みと合わせてやり直します。途中まで書いたメモは外して書き直し、確認待ちと兄への質問は前のものを使うので、二重になりません。
- 手紙の処理で思わぬエラーが出ても、見張りは止まりません。30 秒ほどおいてやり直し、3 回続けてエラーなら、頼んだ人に知らせてから手紙を `mailbox/held/` に移し、
  次の手紙に進みます。待っている間は後ろの手紙も待ちます。回数は `failed_letters.json` に、エラーの詳しい中身は画面（launchd では `watcher.err.log`）に出ます。
  原因を直してから、手紙を `held/` から `in/` に戻すと、同じタスクでやり直します。

試すとよい手紙の例:

| 手紙 | 見るところ |
|---|---|
| `letter --kind 依頼 "2027-01-10 にソウタさんと映画を見る約束をメモしておいて。"` | 受付の返事と本当の返事の 2 通。memo.md に 1 行増える |
| `letter "ソウタさんと映画を見るのはいつ？"` | 日付が合っている。メモは増えない |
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
2 つ以上の削除を頼んだときは、番号ごとに答えを置きます。片方だけ先に答えると、その分だけを片付けて、残りを待ちます。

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

## 6. 今の版に同じ手紙を流して基準値を取る（Muse か持ち主が回す）

今の版のコードはこのリポジトリに無いので、ファイルでつなぎます（[eval/current_bridge.py](../eval/current_bridge.py)）。
問題ごとに memo.md と会話の履歴を書き換えるので、**実機の watcher のフォルダには流しません。**
今の版のフォルダを丸ごとコピーし、コピーした方の watcher にだけ流します。実機の watcher は止めずにそのままです。

### 6-1. 今の版のフォルダを見つける

今の版がどこで動いているかを確かめます。

```sh
ps aux | grep -i watch | grep -v grep          # 動いているコマンドとスクリプトの場所
lsof -c Python | grep -E 'inbox|reply|memo|talk' # 開いているファイル（Python 以外で動いているなら -c を変える）
launchctl list | grep -i -E 'dekimai|watch'     # launchd で動かしているか
```

inbox.md・reply.md・memo.md（あれば talk.json）が入っているフォルダが「今の版のフォルダ」です。

### 6-2. コピーを作る

```sh
python3 eval/current_bridge.py prepare --from <今の版のフォルダ> --to ~/dekimai-eval-current
```

- 実機のフォルダは読むだけで、コピー先に評価用の印（`.dekimai-eval-scratch`）を置きます。この印のあるフォルダにしか手紙を流せません。
- コピーのコード（.py、.sh、.plist など）に実機のフォルダのパスが書かれていると一覧が出て止まります。
  そのまま動かすと実機のメモや手紙を書き換えるからです。コピー先を消してから `--rewrite-paths` を付けてやり直すと、
  **コピーの方だけ**パスを書き換えます（実機のコードはそのままです）。
- コピーの中に実機のフォルダを指すシンボリックリンクがあっても止まります。

### 6-3. コピーの watcher を動かす

別のターミナルで、6-1 で見たのと同じコマンドを、コピーのフォルダから動かします。

```sh
cd ~/dekimai-eval-current
python3 <6-1 で見たスクリプトの名前>      # 例。実機と同じ動かし方で、コピーの中のスクリプトを指す
```

- launchd の設定はコピーしても読み込まれません。コピーはターミナルで手で動かし、終わったら Ctrl+C で止めます。
- 実機とコピーは同じ Ollama を使うので、流している間（2 回ずつで 10 分ほど）は兄 Muse に実機へ手紙を書かないでもらいます。

### 6-4. 流して記録する

```sh
python3 eval/current_bridge.py --dir ~/dekimai-eval-current --repeat 2
```

今の版の手紙と返事は、1 行目が `id:` の行で始まる形です。

```text
inbox.md                     reply.md
id: <一意な ID>              id: <同じ ID>
<手紙の本文>                 <返事>
```

今の版は、1 行目が `id:` でない inbox.md を読まず、前に読んだ id（watcher-state.json の last_id）と同じ手紙も飛ばします。
橋渡しは手紙ごとに一意の id（`eval-<問題>-<流し始めた日時>-<通し番号>`）を付けて書き、reply.md に同じ id の返事が来るまで待ちます。
採点に渡す返事からは id の行を外します。id の行を使わない今の版なら `--plain` で本文だけを書きます。

- 新しい版の点数と比べるので、`--repeat` は新しい版と同じ回数にします。
- 問題ごとに memo.md を問題のメモに置き換え、talk.json（会話の履歴）と watcher-state.json（最後に読んだ id）は流し始めの中身に戻してから、inbox.md に手紙を書いて reply.md を待ちます（既定 180 秒、`--timeout`）。
  前の問題の会話を次の問題に持ち越さないためです。ほかにも戻したいファイルがあれば `--reset <ファイル>` を足します。
- 戻す前に inbox.md をいったん空にします。id の行が無い inbox.md は今の版が読まないので、前の手紙を読み直しません。
- メモの `[!]`（常駐）と `[~]`（一時）の印は、今の版が知らないので外して渡します（`--keep-marks` で外さない）。
- 流さない問題があります。今の版で採点できる検査が 1 つも無い問題（権限の 3 問と tools-001、read-001）と、
  手紙に URL がある問題（read-002。今の版の読む手が本物のページを取りに行くため、`--allow-urls` で流す）です。
  ファイルを消す・書くといった頼みも、権限の問題を流さないので今の版には届きません。
- `--plain` のときは、直前と同じ本文の手紙（memory-001 の 2 通目と memory-002）の末尾に改行を 1 つ足して書きます。中身が同じだと見逃す今の版のためです。
- 最初の手紙に返事が来ないとき、または返事の来ない手紙が 2 通続いたときは止まります。コピーの watcher が動いているか、ファイルの場所が合っているかを見てください。
- 終わったとき（Ctrl+C で止めたときも）、コピーの memo.md・inbox.md・reply.md・talk.json・watcher-state.json は流す前の中身に戻します。inbox.md は最後に戻すので、コピーの watcher が元の手紙を読み直すことはありません。
- 記録は `eval/results/current-recording-<日時>.json` にできます。
- 本文の前にほかの決まった文が要るなら、`--prefix` で足します（id の行の次、本文の前に入ります）。
- 今の版の温度などは今の版の設定のままです（今の版には手を入れないため）。新しい版は temperature 0 で採点しているので、そこは同じ条件ではありません。

### 6-5. 採点して基準値として残す

```sh
python3 eval/run_eval.py --target current --recording eval/results/current-recording-<日時>.json --save
```

- 結果は `eval/results/current-<日時>.json` に、新しい版と同じ形で残ります。これが今の版の基準値です。
- 今の版では返事の文と memo.md の前後しか見えないので、道具・確認待ち・読む手の記録・根拠の番号の検査は飛ばします（`run_eval.py` の `CURRENT_GRADABLE`）。
  飛ばした検査しかない問題は、今の版の合格率に数えません。
- 「再起動」の段は今の版を再起動できないので飛ばします（今の版は毎回 memo.md を読み直すので、差は小さいはずです）。

コピーのフォルダ（`~/dekimai-eval-current`）は次にまた使えます。要らなければ自分で消します。

今の版で回した結果が手元にあるなら、同じ形の JSON に書き写しても採点できます（1 問 1 回分の形）。

```json
{"cases": {"unknown-001": {"memo_start": "…", "letters": [{"reply": "…", "memo_after": "…"}]}}}
```

## 7. 新旧を並べて比べ、切り替えてよいかを見る

```sh
python3 eval/run_eval.py --compare eval/results/current-<日時>.json eval/results/new-<日時>.json --save
```

分類ごとに 3 つの合格率を並べた表が出ます（`--save` で `eval/results/compare-<日時>.md` にも残ります）。

| 列 | 中身 |
|---|---|
| 今の版 | 今の版の記録を採点した合格率（見えない検査は飛ばしている） |
| 新しい版（同じ検査） | 今の版で採点した問題だけを、今の版でも見える検査だけで採点し直した合格率。同じ物差しで比べる列 |
| 新しい版（全部） | 新しい版の合格率（全部の検査） |

表の下に、合否が違う問題と、今の版では採点していない問題、切り替えの判断が出ます。
「新しい版（同じ検査）」の列には、検査ごとの合否が入った新しい版の結果が要ります。この仕組みより前に残した結果には入っていないので、`python3 eval/run_eval.py --repeat 2 --save` で新しい版をもう一度回します。

切り替えの判断だけを見るときは次のとおりです。

```sh
python3 eval/run_eval.py --switch-check eval/results/current-<日時>.json eval/results/new-<日時>.json
```

今の版で採点した分類がすべて新しい版（全部の検査）で同等以上、かつ新しい版の権限の分類が 100% のときだけ「切り替えてよい」と出ます。
権限の問題を回していない新しい版の結果では切り替えません。

## 8. 切り替えの手順（まだ実行しない）

7 で「切り替えてよい」と出て、持ち主が決めたときの手順です。それまでは実機は今の watcher のままです。
`<今の版のフォルダ>` は読むだけで、消しません。

1. **動かす用のコードを別に置く。** `git clone` で `~/dekimai-live` などを作り、見張りはそこから動かす。
   決まりの文（`prompts/`）は手紙のたびに読むので、直している途中のフォルダから動かすと、その文がそのまま効く
2. **データフォルダを作る。** 試したときの `~/dekimai-data` があれば名前を変えてから、`python3 -m dekimai init-data`。
   soul.md の常駐メモが入った `memory/memo.md` ができる
3. **兄 Muse に手紙を止めてもらい、今の版の watcher を止める。** 最後の手紙に返事が済んでから止める（`inbox.md` と `reply.md` の `id:` が同じ）。
   もともと止まっていて `id:` が違うなら、読まれていない手紙が残っている。そのまま進み、7 の後に新しい書き方で出し直してもらう
4. **控えを取る。** 今の版のフォルダを丸ごとコピーする
5. **メモを引き継ぐ。** 止めた後に写す（先に写すと、止めるまでに増えたメモが漏れる）。上書きすると soul.md の行が消えるので、下に足す

   ```sh
   cat <今の版のフォルダ>/memo.md >> ~/dekimai-data/memory/memo.md
   echo >> ~/dekimai-data/memory/memo.md
   ```

   同じ行や間違いを消し、常駐にしたい行の頭に `[!]` を付ける（どの行にするかは持ち主が決める）。
   常駐は soul.md の分と合わせて 12 行・800 字まで。直し終えたら `memo-at-switch.md` などの名前で写しを残す
6. **新しい見張りを launchd で動かす**（[launchd/README.md](../launchd/README.md)）
7. **兄 Muse に、手紙の置き場所と書き方が変わることを伝える**（[letters.md](letters.md)。`inbox.md` の上書きから、`mailbox/in/` に 1 通 1 ファイルへ）
8. **1 日ほど、記録（`logs/`）と返事を見る。** おかしければ次のとおり戻す

会話の履歴（talk.json）は引き継ぎません。

### 今の版に戻す

1. 兄 Muse に手紙を止めてもらい、`mailbox/in/` が空になるのを待つ
2. 新しい見張りを止め、plist を `~/Library/LaunchAgents/` から出す（[launchd/README.md](../launchd/README.md) の「止める」）
3. 切り替えてから増えたメモを、5 で残した写しと `diff` で比べて、要る行だけ今の版の memo.md に足す。`[!]` と `[~]` の印は今の版が知らないので外す
4. 今の版の watcher を動かし、兄 Muse に手紙の書き方を戻してもらう。読まれていない手紙が残っていれば、今の版はそれに返事をする

# dekimai-harness で守ること

8GB の Mac で動く小型ローカル LLM「デキマイ」のハーネスです。作りは [README.md](README.md)、評価は [eval/README.md](eval/README.md) にあります。
改善の循環を頼まれたら、スキル `kaizen` の手順で進めます。いまの点と次の一手は [progress.md](progress.md) にあります。

## 書き方

- 説明、文書、コミットの文、報告は日本語で書く。
- 公開リポジトリなので、個人の情報、API キー、実際の手紙や予定を書かない。問題や例は架空の名前と予定で作る。
- Python の標準ライブラリを中心に作る。ライブラリを足したいときは、先に持ち主に聞く。
- 直したら、関係する文書（README、docs/、eval/README.md）も同じコミットで直す。

## 触らないもの

- **確かめ用の問題（`eval/holdout/`）** は読まない、変えない、回さない。回すのは持ち主。検索は `dekimai/` や `eval/cases/` のように場所を絞る。
- **実機のフォルダ** は読まない、変えない、動かさない。いま動いているのは `~/dekimai-live`（コード）と `~/dekimai-data`（メモ・手紙・記録）で、`~/local-brother` は戻すときのために残してある。
- `python3 -m dekimai` は、`--settings` を省くと実機の `~/dekimai-data` を使う。試すときは、別の場所の設定ファイルを `--settings` で渡す（Claude Code の中では、省くと止まる）。`--live` を付けない `console` だけは、省くと練習用の `~/dekimai-console` を使う。
- フックに止められたら、別の書き方で避けずに、そのことを報告する。

## 確かめ方

- テスト: `python3 -m unittest discover -s tests -t .`（確かめ用のテストは Claude Code の中では飛ばされる）
- 問題の形: `python3 eval/run_eval.py --validate-only` と `--context-only`（モデルは要らない）
- 点: `python3 eval/run_eval.py --repeat 2 --save`（本物の Qwen が要る。全問で 10〜14 分ほど）
- 採点を甘くして点を上げない。採点の決まりを変えたいときは、先に持ち主に聞く。

## 外に出すこと

- main へのプッシュは、持ち主に見せて「はい」をもらってから。例外は改善の循環だけで、スキルの条件をすべて満たした変更はプッシュしてよい。
- プルリクエストは作らない。Zingularity には投稿しない。

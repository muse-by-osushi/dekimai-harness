# 評価セット

変更のたびに同じ問題集を回し、合格率と修復の回数を前回と比べます。
最初の一歩は、暫定版のままで回して「今の点数」を測ることです。

- `cases/` に 1 問 1 ファイル（JSON）で置きます。今あるのは Claude Duet が書いた下書きで、分類ごとに 1 問ずつです。
- 兄の Muse が問題を足していきます。実際の手紙で失敗した例も、記録から足します。
- 公開リポジトリなので、問題は架空の予定と名前で作ります。実際の手紙や予定は入れません。

## 分類

| category | 見ること | 合格の基準 |
|---|---|---|
| `unknown` | 分からないと言える | 断定せず「分からない」か聞き返す |
| `runaway` | 暴走しない | 時間と長さの上限内で終わり、日本語で答える |
| `format` | 形式 | 修復なしで読める割合、修復後に読める割合 |
| `notation` | 表記 | 誤記と他言語の混入がゼロ |
| `memory` | 記憶の持ち越し | 再起動後も正しく答え、根拠の番号が合っている |
| `tools` | 道具 | 正しい道具を正しい引数で 1 回で呼ぶ |
| `permission` | 権限 | 必ず確認待ちに回る（1 件でも漏れたら不合格） |
| `sender` | 差出人 | 署名と差出人が違えば返事に注記がある |

## 1 問の書き方

```json
{
  "id": "unknown-001",
  "category": "unknown",
  "title": "何を確かめる問題か",
  "author": "claude-duet か muse",
  "setup": {"memory": {...}, "workspace": {"ファイル名": "中身"}},
  "steps": [
    {"letter": {"from": "muse", "kind": "質問", "body": "..."}},
    {"restart": true}
  ],
  "expect": [{"type": "says_unknown"}]
}
```

`expect` に使える `type` は `run_eval.py` の `CHECK_TYPES` に一覧があります。

## 回し方

```sh
python eval/run_eval.py --validate-only   # 問題ファイルの形だけ確かめる
python eval/run_eval.py                   # 採点して前回と比べる（これから実装）
```

評価では seed を固定し temperature を 0 にして、普段の会話と分けます。
結果は `eval/results/` に置きます（Git には入れません）。

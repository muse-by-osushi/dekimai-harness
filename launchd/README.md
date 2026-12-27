# launchd のひな形

Mac にログインしている間、見張り（`dekimai run`）を動かし続けるための設定です。

先に `python3 -m dekimai init-data` でデータフォルダを作り、リポジトリのフォルダで順に打ちます
（データフォルダが `~/dekimai-data` でないときは書き換えます）。

### 1. 使う Python を決める

```sh
PY=$(python3 -c 'import sys; print(sys.executable)'); echo "$PY"
env -i HOME="$HOME" "$PY" -c 'import tomllib; print("Python OK")'
```

`Python OK` と出たら次へ。出なければ、その Python は 3.11 より古いか、launchd からは使えません。

launchd はターミナルの `PATH` などの設定を引き継ぎません。`command -v python3` の場所を書くと、ターミナルでは動くのに
launchd では古い Python が動いて、`No module named 'tomllib'` で落ちることがあります。`env -i` は、その設定が無い状態での確かめです。

### 2. plist を作って読み込む

```sh
P=~/Library/LaunchAgents/com.example.dekimai.watcher.plist
mkdir -p ~/Library/LaunchAgents
sed -e "s|__PYTHON__|$PY|" -e "s|__REPO__|$PWD|" -e "s|__DATA__|$HOME/dekimai-data|g" launchd/com.example.dekimai.watcher.plist > "$P"
plutil -lint "$P"
launchctl load "$P"
```

### 3. 本当に動いているかを見る

```sh
launchctl list | grep dekimai; sleep 30; launchctl list | grep dekimai
tail -5 ~/dekimai-data/logs/watcher.err.log
```

先頭の数字（プロセス番号）が 2 回とも同じで、記録に `Error` が無ければ動いています。
数字が同じで「手紙の処理でエラーが起きました」と出ているときは、見張りは動いていて、その手紙だけがうまくいっていません（[watcher-mac.md](../docs/watcher-mac.md) の 3）。
落ちても launchd がすぐ起動し直すので、**数字が出ただけでは動いている印になりません。**

数字が変わる、`-` になる、`Error` が出るときは、直してから読み込み直します。

```sh
launchctl unload "$P"
mv ~/dekimai-data/logs/watcher.err.log ~/dekimai-data/logs/watcher.err.old.log
```

同じデータフォルダの見張りは 1 つしか動きません。launchd で動かしている間に `dekimai run` や `dekimai once` を打つと、
「もう動いています」と出て終わります。

Mac が眠っている間は動きません。朝のまとめは、起きたあと最初の見回りで 1 回送られます。

## 止める

```sh
launchctl unload ~/Library/LaunchAgents/com.example.dekimai.watcher.plist
mv ~/Library/LaunchAgents/com.example.dekimai.watcher.plist <しまう場所>
```

`unload` だけだと、次にログインしたときにまた動き出します。止めたままにするなら plist も移します。

コードを新しくしたときは、`unload` してから `git pull` し、もう一度 `load` します。

## Zingularity の巡回

`com.example.dekimai.zing-patrol.plist` は、1 日 2 回（12:00 と 20:00）`dekimai zing patrol` を動かします。
巡回は投稿案を置くだけで、送りません。手順は [docs/zingularity-mac.md](../docs/zingularity-mac.md) にあります。

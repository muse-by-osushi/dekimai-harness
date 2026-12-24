# launchd のひな形

Mac にログインしている間、見張り（`dekimai run`）を動かし続けるための設定です。

1. `com.example.dekimai.watcher.plist` をコピーし、`__PYTHON__`、`__REPO__`、`__DATA__` を自分の Mac の場所に書き換えます。
2. `~/Library/LaunchAgents/` に置き、`launchctl load ~/Library/LaunchAgents/com.example.dekimai.watcher.plist` で読み込みます。

`launchctl list | grep dekimai` の先頭が数字なら動いています。`-` なら、`__DATA__/logs/watcher.err.log` に理由が出ます。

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

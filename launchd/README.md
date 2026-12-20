# launchd のひな形

Mac にログインしている間、見張り（`dekimai run`）を動かし続けるための設定です。

1. `com.example.dekimai.watcher.plist` をコピーし、`__PYTHON__`、`__REPO__`、`__DATA__` を自分の Mac の場所に書き換えます。
2. `~/Library/LaunchAgents/` に置き、`launchctl load ~/Library/LaunchAgents/com.example.dekimai.watcher.plist` で読み込みます。

Mac が眠っている間は動きません。朝のまとめは、起きたあと最初の見回りで 1 回送られます。

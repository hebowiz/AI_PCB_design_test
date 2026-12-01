# Windowsでの固定CADコピー

Codexがmainの作業ルート・未コミット変更・対象設計SHAを確認する。人間用CADは通常フォルダで、Git操作を人間へ求めない。KiCadエディタを閉じ、対象ファイルが保存済みであることを確認する。

```powershell
$repo = (git rev-parse --show-toplevel).Trim()
git fetch origin
git status --short
python "$repo/tools/design_review/publish_cad.py" --repo "$repo" --commit <設計の完全SHA> --project 01_New_Design/kicad_direct --dest "$repo/review/A-2" --local-models <既存プロジェクトのmodels/vendorの絶対パス>
```

ローカル限定モデルが不要なら`--local-models`を省略する。スクリプトはGitの確定版を読み、source.jsonへ元SHAとハッシュを保存する。初回は新規または空フォルダだけを使う。更新時は既存コピーの変更・削除・追加CADを検出して停止する。強制上書きオプションはない。

人間実演は同じコマンドの保存先を`human-edit/A-2`とし、AI側にも共通の修正前SHAを用意する。既存実演を新しい起点で上書きしない。人間編集を取り込んだ後は、保存済みコミットの内容がコピーと一致するときだけ`--adopt`で基準を更新できる。この操作はCADを書き換えず、一致しなければ停止する。

CADの相対ライブラリ・3D参照を確認し、標準ライブラリのインストールも確認する。古いWorktreeの移動・削除・resetや設計の再生成は行わない。通常フォルダへのコピーと設計検証の結果は区別する。

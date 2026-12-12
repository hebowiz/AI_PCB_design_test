# AIによるPCB編集中の記録

高密度記録を依頼された案件で使う。配置、配線、採否、品質判定の方針は設計側で決める。記録のために案を増やしたり、配線を分割したり、ゾーンを再充填したりしない。過去の設計を推測で再現しない。

## 準備

[README](README.md)に従い専用venvを構築する。ツールのあるリポジトリ直下で次を実行する。案件名と基板のパスを設定し、既存記録と結合するときはそのprofile.jsonと原点を引き継ぐ。初回は例の画角を実際の設計領域に合わせる。

```powershell
$tools = (Resolve-Path tools/pcb_timelapse).Path
$py = Join-Path $tools '.venv/Scripts/python.exe'
$cli = Join-Path $tools 'cli.py'
$env:KICAD_PYTHON = Join-Path $env:LOCALAPPDATA 'Programs/KiCad/10.0/bin/python.exe'
$session = & $py $cli dense --case Demo --bounds -8 -20 30 60
if ($LASTEXITCODE -ne 0) { throw '記録準備に失敗しました' }
$env:PCB_TIMELAPSE_SESSION = $session
$env:PCB_TIMELAPSE_TOOLS = $tools
$session
```

既存画角なら上の `--bounds -8 -20 30 60` を `--profile <profile.jsonのパス> --origin X Y` に置き換える。任意の `--target <作業PCBパス>` で開始時のGit情報を記録する。SHAは途中状態の版を表さない。ブランチを切り替える際は別セッションにする。

別ターミナルから専用venvで `& $py $cli render $session --follow` を実行する。別ターミナルでは上記のパス変数を設定し、表示されたセッションの絶対パスを使う。記録準備コマンドを再実行すると新しいセッションになる。負荷を避ける場合は設計後にまとめて描画できる。

## 編集スクリプト

同じ環境変数を渡してKiCad付属Pythonで起動する。1セッションに対して編集者は同時に1つ。次は記録位置の例で、boardは編集中のBOARD。

```python
import os
import sys
sys.path.insert(0, os.environ["PCB_TIMELAPSE_TOOLS"])
from pcb_capture import Capture

record = Capture(every=1, minimum_seconds=0)
record(board, "初期状態", force=True)
# 例：配置案を実際に反映した直後
record(board, "C5移動", "trial")
# 例：元の配置を復元した直後
record(board, "C5復元", "undo")
# 例：1接続分の配線を追加し終えた直後
record(board, "給電経路追加", "accepted")
# 例：設計側で必要な充填を終えた時点
record(board, "最終状態", force=True)
```

部品の配置・回転、配線1経路の追加・変更・削除、ビア操作、ゾーンの追加・編集・充填、設計案の切替が目安。線分追加ループの外で呼ぶ。acceptedは設計スクリプトが採った状態で、人間の承認を意味しない。試行開始と取消しは実際の操作後に記録する。250枚は規模の目安で、ノルマは設けない。

戻り値は取得番号。環境変数未設定、enabled=False、間引き時はNone。everyは呼出し回数、minimum_secondsは直前の記録開始からの最短秒数。force=Trueで間引きを解除できる。保存失敗や競合は例外となる。設計処理を優先する場合は呼出し側で記録例外をログに残し、record.enabled=Falseで記録を切る。空き容量を確認し、失敗した状態を取得済みと扱わない。

## 確認・終了

```powershell
& $py $cli status --case Demo --mode dense
& $py $cli video $session --fps 10
# 最後の取得が済んだら入力を閉じる
& $py $cli seal $session
Remove-Item Env:PCB_TIMELAPSE_SESSION
# followが動いていない場合、または異常終了後
& $py $cli render $session
& $py $cli status --case Demo --mode dense
& $py $cli video $session
```

sealは入力を永久に閉じる。稼働中のfollowは残りを処理して終了する。中断時は同じセッションでrenderを再実行する。未封印で待機も続けるなら--followを付ける。描画失敗時はその番号で止まるため、原因を解消してから再開する。完了の目安はsealed=true、pending=0、state=stopped。サンプル動画は同じセッションのvideos配下に保存する。期間、フレーム範囲、結合の指定はREADMEと共通。

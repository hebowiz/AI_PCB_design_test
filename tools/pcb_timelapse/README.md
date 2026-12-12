# PCB設計タイムラプス

## 高密度記録 v1.2.0

編集スクリプトから直接記録するときは[AI向け手順](AI_CAPTURE.md)に従う。専用venvで`dense --case Demo --bounds -8 -20 30 60`を実行し、出力先を環境変数PCB_TIMELAPSE_SESSIONに渡す。KiCad付属Pythonで`from pcb_capture import Capture`、`record = Capture()`、1操作ごとに`record(board, "配線追加", "trial")`と呼ぶ。描画は別プロセスで`render <session> --follow`、終了は`seal <session>`。後から`render <session>`で残りを処理できる。KiCad 10.0.8で確認済み。追加パッケージは不要。

KiCadのFormatBoardToFormatterで編集中の基板を文字列にし、スナップショット、取得記録の順で一時ファイルから公開する。設計中のPCBには保存しない。保存時間は設計処理に加わる。queueの連番JSONには操作名、採否、取得時刻、PCBハッシュ、取得記録公開前までのsave_msが残る。doneの同番号に対応フレーム、重複判定、処理秒数が残る。再開時は完了記録を参照する。異常終了時に残った一時PNGは動画に含まない。連続する同一画像は1枚にまとめ、A→B→Aは保持する。

1セッションの記録方式は1つに限定する。監視と直接記録の出力は別セッションで、連続する期間だけを指定順に結合する。重なる期間は自動で統合しない。描画は1セッションにつき1プロセス。取得・描画のロックは別で、描画待ち件数の上限は設けない。ディスク容量と書込速度に依存し、スナップショット、JSON、PNGは自動削除しない。

`status --mode dense`と`video --latest --case Demo --mode dense`で件数を確認できる。動画のprogressはセッション順で、rendered_framesは範囲指定前の完成枚数、pendingは処理中を含む未完了件数。denseではcapturedが取得数、processedが重複を含む処理済み件数。liveとgitでは待ち件数は直近の報告値で、旧版など報告がない場合はnull。動画のframesは抽出後の枚数。標準の--latestは従来どおりlive。

### A-2コピーでの測定

KiCad 10.0.8、縦1080×1920、約150ms間隔で初期状態、C5移動6回と復元、6ネットの配線削除と復元、最後の同一状態を記録した。試験用の操作であり、実際の設計履歴には含めない。

| 方法 | 完成画像 | 操作時間（待機含む） |
| --- | ---: | ---: |
| 記録なし | 0 | 3.164秒 |
| ファイル保存と監視 1秒、安定待ち0.5秒 | 1 | 3.331秒 |
| ファイル保存と監視 0.04秒、安定待ち0.025秒 | 12 | 3.333秒 |
| 直接記録、後で描画 | 20 | 3.396秒 |

直接記録は平均11.0ms/回、描画は平均0.96秒/枚。21件を全て保存し、最後の1件だけ画像が重複した。250件を間隔なしで保存した別試験では約3.05秒、スナップショットだけで約67MiB。処理時間は基板、ディスク、同時負荷に依存する。

再測定には試験専用の空フォルダに元PCBをtest.kicad_pcbとしてコピーする。KiCad付属Pythonで`benchmark_dense.py <元PCB> <試験フォルダ> [watchまたはdenseセッションのパス]`を実行する。末尾省略は記録なし。watchではあらかじめ試験コピーを監視して初回記録を待ち、終了後に監視を止める。各条件で別フォルダを使う。

KiCadの保存済みPCBから、固定画角のPNGとMP4を作るPython CLI。設計用PCBへの書き込み、GUI操作、DRC、ゾーンの再充填は行わない。Git履歴の取得、リアルタイム記録、動画生成を独立して実行する。

## 実行環境と別PCでの構築

標準の実行環境はWindows x64のPython 3.11.9で作る専用venvとする。直接依存は[requirements.txt](requirements.txt)の`Pillow==12.3.0`だけ。KiCad付属Pythonで`pcbnew`を実行し、そのプロセスからvenv内のPillowを読み込む。KiCadや他プロジェクトのPythonにはパッケージを追加しない。3D描画は未実装。

外部ツールはKiCad、Git、FFmpegを別途用意する。KiCad 10.0.8とその付属Python 3.11.5 x64、Git 2.46.0.windows.1、FFmpeg 8.0の`libx264`で検証した。GitとFFmpegはPATHから呼び出す。FFmpegがPATHにない場合は`video --ffmpeg <実行ファイル>`で指定できる。

PowerShellでリポジトリのルートへ移動し、初回に次を実行する。`py -3.11`が別のパッチ版を指す場合は、会社で承認されたPython 3.11.9 x64の実行ファイルを`$basePython`に指定する。バージョン検査が失敗したまま進めない。

```powershell
$tlHome = Join-Path (Get-Location) 'tools/pcb_timelapse'
$tlVenv = Join-Path $tlHome '.venv'
$basePython = (py -3.11 -c "import sys; print(sys.executable)").Trim()
& $basePython -c "import sys,platform; assert sys.version_info[:3] == (3,11,9) and platform.machine().upper() == 'AMD64', 'Python 3.11.9 Windows x64 required'; print(sys.version)"
if ($LASTEXITCODE -ne 0) { throw 'Pythonの版とアーキテクチャを確認してください' }
if (Test-Path $tlVenv) { throw '既存venvを上書きせず、版と用途を確認してください' }
& $basePython -m venv $tlVenv
if ($LASTEXITCODE -ne 0) { throw 'venvの作成に失敗しました' }
$tlPython = Join-Path $tlVenv 'Scripts/python.exe'
& $tlPython -m pip --isolated --disable-pip-version-check install --only-binary=:all: -r (Join-Path $tlHome 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw '依存パッケージの導入に失敗しました' }
& $tlPython -m pip check
```

社内の承認済み配布元を使う場合は、pipへ`--index-url`、または承認済みwheelフォルダを指定する`--no-index --find-links`を追加する。対象wheelはCPython 3.11・Windows x64向けのPillow 12.3.0。venvのコピーによる移設はせず、移植先の同じPython版から作り直す。`.venv/`は既存のGit除外規則で管理対象外となる。venv内の`pyvenv.cfg`には作成したPCのパスが入るが、Gitへは保存しない。

2回目以降はvenvを作り直さず、次の変数設定から実行する。activateは不要。すべてのCLI操作で`$tlPython`を明示する。

```powershell
$tlHome = Join-Path (Get-Location) 'tools/pcb_timelapse'
$tlPython = Join-Path $tlHome '.venv/Scripts/python.exe'
$tl = Join-Path $tlHome 'cli.py'
$tlRoot = Join-Path (Get-Location) 'timelapse'
# KiCadの導入先に合わせて選ぶ。以下はユーザー単位インストールの例。
$env:KICAD_PYTHON = Join-Path $env:LOCALAPPDATA 'Programs/KiCad/10.0/bin/python.exe'
# 全ユーザー向けインストールなら、例えば次の指定を使う。
# $env:KICAD_PYTHON = Join-Path $env:ProgramFiles 'KiCad/10.0/bin/python.exe'
& $tlPython $tl --help
& $tlPython -c "import sys,PIL; print(sys.executable); print(sys.version); print(sys.prefix != sys.base_prefix); print(PIL.__version__, PIL.__file__)"
```

`--kicad-python <実行ファイル>`でもKiCad付属Pythonを指定できる。ツールは起動に使ったPythonからPillowの実体を探し、その`site-packages`を描画子プロセスへ渡す。子プロセス内の`sys.path`の先頭にだけ追加し、既存環境のファイル・恒久設定は変更しない。CLI側にPillowがない場合はエラーとし、KiCad側の別バージョンへ暗黙には切り替えない。`--packages`による明示指定も可能だが、通常は専用venvからの自動選択を使う。

Pillowはネイティブ拡張を含むため、KiCad側もCPython 3.11 x64であることを確認する。新しいKiCadが別のPython版を同梱している場合、この構成の互換性は未確認。既存の`pcbnew`を通常Pythonのvenvへコピーせず、KiCad付属Pythonを維持する。

```powershell
$tlPackages = (& $tlPython -c "import pathlib,PIL; print(pathlib.Path(PIL.__file__).resolve().parent.parent)").Trim()
& $env:KICAD_PYTHON -B -c "import sys; sys.path.insert(0,sys.argv[1]); import pcbnew,PIL; import PIL._imaging; print(sys.executable); print(sys.version); print(pcbnew.Version(),pcbnew.__file__); print(PIL.__version__,PIL.__file__)" $tlPackages
```

各セッションの`session.json`には監視側Pythonの実体・版・venv判定、描画側Python、Pillowの選択先を記録する。ローカルの監査情報には絶対パスを保存するが、コードやrequirementsは個人PCの固定パスを使わない。

## 環境切替時の記録再開

旧セッションを`stop`で正常終了し、`status`が`stopped`、`events.jsonl`の終了記録がエラーなしであることを確認する。旧セッションの画像、スナップショット、動画、メタデータは残す。新環境では旧スナップショットの再描画が既存PNGと一致することと、テスト用PCBの監視・動画生成・正常終了を確認する。

```powershell
$oldSession = '<旧セッションのパス>'
& $tlPython $tl stop $oldSession --wait 45
$oldStatus = Get-Content (Join-Path $oldSession 'status.json') -Raw | ConvertFrom-Json
if ($oldStatus.state -ne 'stopped') { throw '旧セッションの正常終了を確認してください' }
$oldConfig = Get-Content (Join-Path $oldSession 'session.json') -Raw | ConvertFrom-Json
$pcb = $oldConfig.source.pcb
& $tlPython $tl watch $pcb --case $oldConfig.case --root $tlRoot `
  --profile (Join-Path $oldSession 'profile.json') `
  --origin ($oldConfig.origin_mm[0]) ($oldConfig.origin_mm[1]) `
  --interval $oldConfig.interval --settle $oldConfig.settle `
  --queue-size $oldConfig.queue_size --final-timeout $oldConfig.final_timeout `
  --render-timeout $oldConfig.runtime.timeout --background
```

監視対象が設計工程で変わっていないか確認したうえで、旧設定を引き継ぐ。新しいセッションが作成されるため、旧記録を上書きしない。`--background`は起動元のターミナルやCodexのターンから独立したプロセスで動く。起動コマンド終了後、別コマンドで`status`と初回フレームを確認する。OS終了を越える自動再開は行わない。

旧新セッションは同じ案件名・プロファイルなら、後述の`video <旧> <新> --combine`で結合できる。移植検証が失敗した場合は、新環境の失敗内容と出力を保存し、旧環境のPython・KiCad Python・`--packages`を使って別セッションで記録を再開する。

## Git履歴から生成

```powershell
& $tlPython $tl history --case A-2-redesign --root $tlRoot `
  --branch codex/a2-pcb-redesign `
  --pcb 01_New_Design/kicad_direct/a2_blocks.kicad_pcb `
  --bounds -8 -20 180 135
```

選択ブランチのfirst-parent履歴を古い順にたどり、対象PCBのGit blobが変わった版を読む。各版は`git cat-file`で取得するため、作業中のWorktree、インデックス、ブランチを変更しない。マージコミットでは、選択ブランチへ取り込まれた結果を記録し、他ブランチの途中経過は混ぜない。

`--start <SHA>`と`--end <SHA>`で範囲を指定する。両端を含み、範囲の最初のPCBを初期状態として記録する。どちらも選択ブランチのfirst-parent上に存在する必要がある。対象パスが存在しない版は画像を作らない。削除・改名そのものを空の基板へ置き換えることもない。改名後は`--pcb`を変えて別記録にする。履歴の生成に失敗した場合は、そのセッションを`failed`として残し、途中までの画像を削除しない。

旧A-2の経過は、例えば`--branch codex/a2-quality-refinement --pcb 01_New_Design/kicad_direct/a2_usb_uart.kicad_pcb`で取得する。再設計とは別案件名`--case A-2-legacy`で保存する。

## 固定画角と原点

`--bounds XMIN YMIN XMAX YMAX`はmm単位の設計領域。描画中心はこの領域の中心、倍率は領域を収める固定値になる。縦横比が画像と異なる場合は余白を加える。初期画像サイズは1920×1080で、`--size 幅 高さ`により変更できる。MP4と共用するため、幅・高さは正の偶数に限る。

表面から見た視点、回転0°、画面の下方向をY正方向とする。B.Cuを青、F.Cuを赤で重ね、保存済みのゾーン、配線、パッド、ビアと穴を表示する。部品外形には表裏のFabとSilkS、基板外形にはEdge.Cutsを使い、リファレンスは白で描画する。内層、ラッツネスト、DRC情報は表示しない。表裏が重なる銅箔は半透明で合成する。

色・透過率・レイヤー・画像サイズ・中心・倍率・向きはセッションの`profile.json`に固定する。既存セッションの設定は編集せず、変更時は新規セッションを作る。`--profile <既存のprofile.json>`で同じ条件を引き継げる。描画コードのSHA256も保存し、記録中にコードが変わった場合は異なる描画を混ぜずエラーにする。

既定の`--normalize outline`では、Edge.Cutsの左上を原点として平行移動する。整数座標で原点を差し引くため、基板全体を移動しただけなら同じ画素になる。外形がない版は`--origin X Y`を原点として扱う。既定値は0,0。外形作成前後の座標系が異なる場合は、既知の設計原点を指定して記録を分け、同じプロファイルで生成する。外形のない基板から原点を推測しない。

`--normalize none`ではPCBの座標をそのまま使う。正規化は平行移動だけであり、回転、反転、寸法変更を補正しない。外形自体の左端・上端が変われば正規化位置も変わる。外形のない初期ブロック配置のように、後の基板より広い領域を使う版を含める場合は、全期間を収める領域を最初に指定する。

描画対象が画角を越えた場合は`events.jsonl`に`clipping_warning`を記録する。倍率は変更しない。領域を広げた新しいセッションで履歴を再生成するか、監視を新規開始する。A-2再設計の初期ブロック案には`-8 -20 180 135`、22×50mmの基板と外側のコネクタには`-8 -20 30 60`を使用した。両者は異なる画角なので、そのままでは結合できない。

## 監視の開始・停止

```powershell
$pcb = '<現在の設計作業用PCBのパス>'
& $tlPython $tl watch $pcb --case A-2-redesign --root $tlRoot `
  --bounds -8 -20 30 60 --interval 1 --background
& $tlPython $tl status --case A-2-redesign --root $tlRoot
```

`watch`は保存先とPIDを表示する。`--background`ではウィンドウを出さず別プロセスで監視する。指定しなければターミナル内で動作し、Ctrl+Cで正常終了する。フォルダを指定する場合、直下のPCBが1個なら監視できる。複数ある場合は誤選択を避けるためエラーになるので、PCBファイルを明示する。

正常停止には、開始時に表示されたセッションの絶対パスを指定する。

```powershell
& $tlPython $tl stop '<セッションの絶対パス>' --wait 30
```

`stop`は停止要求を保存し、描画待ちの処理を終えてから最終状態を取得する。待ち時間を過ぎても停止要求は残るので、`status`で結果を確認する。最終状態が既存フレームと同じなら画像を増やさず、終了イベントから既存フレームを参照する。ファイル破損などで最終状態を取得できなければ、正常終了とせず`failed`とする。強制終了、ログオフ、OS終了では最終記録を保証できない。再開時は新しいセッションを作る。

監視周期は既定1秒、保存内容が変わらないことを確認する期間は`--settle`の既定0.5秒。2回以上の読み取りで同じ内容が得られ、待ち時間を満たしたデータだけを使う。読み取り前後のファイルサイズ・更新時刻、S式の閉じ括弧と文字列、KiCadの読み込み結果も検査する。保存途中、ファイルの一時消失、ネイティブ読み込みエラーは記録して監視を続ける。

画像生成は監視とは別のワーカースレッドからKiCad Pythonの子プロセスで行う。設計処理からは呼び出さない。OS上の優先度を下げ、描画は同時に1件、FFmpegは1スレッドとする。既定の待ち行列は16件。満杯なら`backpressure`を残し、最新の安定状態を次回以降に再試行する。監視間隔より短い変更や、混雑中に消える一時状態をすべて保存する保証はない。負荷を完全にゼロにはできないため、必要に応じて`--interval`を延ばす。

記録開始時には最初に安定して読み取れた状態を保存する。監視元のブランチが変わった場合は、別ブランチの状態を混ぜずに停止する。同じブランチの新しいコミットは継続して記録できる。

## 記録中の動画生成

「現時点までのタイムラプスを作成して」と依頼された場合、Codexは対象案件の最新リアルタイム記録について次を実行し、表示されたMP4の保存先を返す。監視や設計を停止する操作は不要。

```powershell
& $tlPython $tl video --case A-2-redesign --root $tlRoot --latest
```

`--latest`は既定で最新の`live`セッションを選ぶ。Git履歴なら`--mode git`を追加する。開始から現在までとは、選んだ記録セッション内の全完成フレームを指す。別のセッションも含める場合は、保存先を明示して結合する。

```powershell
# 完成済みの全フレーム、既定10fps
& $tlPython $tl video '<セッションの絶対パス>'

# 指定フレーム、両端を含む
& $tlPython $tl video '<セッションの絶対パス>' --from-frame 10 --to-frame 80 --fps 15

# 指定期間、タイムゾーン必須、両端を含む
& $tlPython $tl video '<セッションの絶対パス>' `
  --since '2026-12-09T21:00:00+09:00' --until '2026-12-09T23:00:00+09:00'

# Git履歴と監視記録を指定した順に結合
& $tlPython $tl video '<Gitセッション>' '<liveセッション>' --combine
```

動画生成開始時点の完成済みフレームを固定し、一時フォルダへハードリンク、非対応ならコピーしてFFmpegへ渡す。記録中の未完成PNGや、開始後に完成した画像は含めない。フレーム間の補間、フェード、架空の配線状態の生成は行わない。各保存画像を指定fpsで1フレームずつ再生するため、実際の経過時間に比例した動画ではない。

期間指定の既定は`source_time`。Gitはコミット日時、liveは安定状態を取得した日時を使う。画像を生成した側の日時で絞る場合は`--time-field recorded_at`を指定する。

複数セッションは同一案件・同一プロファイルだけ結合でき、明示的な`--combine`が必要。異なるブランチを日時順に自動統合しない。結合時は引数に指定した順で並べ、各セッション内のフレーム順を保持する。重複する境界フレームもそのまま保持する。フレーム番号による範囲指定は単独セッションに限り、結合時は期間を指定する。

出力はセッション内の`videos/日時_ランダムID.mp4`。同名のJSONに、対象フレーム、元セッション、生成開始の締切時刻、fpsを残す。繰り返し生成しても過去の動画は上書きしない。監視用と異なるWorktreeから実行するときは、記録開始時と同じ`--root`を指定する。

## 保存内容

既定の出力先は、ツールがあるリポジトリの`timelapse/<案件>/<日時>_<gitまたはlive>_<ID>/`。`/timelapse/`全体をGit管理外とする。CADスナップショット、画像、動画、CSV、ローカルパスやエラーログを公開Gitへ追加しない。

| ファイル／フォルダ | 内容 |
| --- | --- |
| `frames/00000001.png`以降 | 完成した連番PNG |
| `snapshots/<SHA256>.kicad_pcb` | 読み取り専用の描画元コピー。ツールは再保存しない |
| `records/00000001.json`以降 | 完成フレームの確定記録。PNG保存後に原子的に公開 |
| `frames.csv` | フレーム番号、記録日時、元データ日時、PCB、SHA256、Git SHA、git/live、ブランチ、開始／変更／終了、画像への相対パス |
| `session.json`、`profile.json` | 対象・実行環境と固定描画条件 |
| `status.json`、`events.jsonl` | 動作状態、PID、エラー、復帰、重複抑止、開始・終了 |
| `videos/` | MP4と、その生成に使ったフレームの一覧 |

PCBのSHA256が直前と同じなら描画しない。データが変わっても生成PNGが直前と同じなら、画像を増やさずイベントとスナップショットを残す。以前の状態へ戻った場合は、直前の画像と異なるので新しいフレームになる。

liveのGit SHAは取得時のリポジトリHEADであり、未コミットのPCBと一致する保証はない。描画した正確な内容はPCBのSHA256と保存したスナップショットで特定する。Git履歴のSHAは取得元コミットそのものを指す。

PNG、完成記録、CSVは一時ファイルから置き換える。動画は完成記録を基準にするため、異常終了でPNGだけが残っても動画へ混入しない。CSVが異常終了時に更新されなかった場合も、個々の`records/*.json`を正本として残す。

## 検証と制約

```powershell
& $tlPython -m unittest discover -s tools/pcb_timelapse -p 'test_*.py' -v

# 実際のA-2を読み、変更試験はテスト用コピーに限定する
$env:TIMELAPSE_KICAD_PYTHON = $env:KICAD_PYTHON
$env:TIMELAPSE_TEST_PCB = $pcb
$env:TIMELAPSE_TEST_OUTPUT = Join-Path $tlRoot '_validation/native-check'
& $tlPython -m unittest discover -s tools/pcb_timelapse -p 'test_*.py' -v
```

標準テストは不完全なS式、固定プロファイル、フォルダの曖昧性、未完成画像と締切時刻、期間のタイムゾーン、分岐したGit履歴の分離を確認する。ネイティブ統合テストはA-2コピーの実描画、重複抑止、部分保存・ファイル消失・KiCad読み込みエラーからの復帰、原点移動後の画素一致、監視中の動画生成、繰り返し生成、範囲指定、正常終了時の最終記録、元PCBの不変を確認する。

表示するゾーンはPCBに保存済みの充填形状だけで、未充填ゾーンを補完しない。空の充填レイヤーはフレーム記録の`unfilled_zone_layers`で確認できる。表裏を重ねる表示では、同じ位置にある銅箔や文字が隠れることがある。ネイティブのポリゴン変換を使うが、寸法線など任意の全描画オブジェクト、すべてのKiCad版・フォントでの一致は検証していない。検証環境と異なるランタイムで生成したセッションを結合する場合は、見た目も確認する。

監視用プロセスが参照しているツールのWorktreeと出力フォルダは、停止するまで移動・削除しない。ディスク残量の監視や自動削除、OS再起動後の自動再開は実装していない。

`cli.py`は取得・記録・動画化、`render_2d.py`は描画を担当する。将来の3Dは新しいバックエンドとプロファイル識別子で追加する。既存の品質検査用`render_pcb_comparison.py`を参考に銅箔ポリゴンを読むが、既存CLIのimportや改変はしていない。

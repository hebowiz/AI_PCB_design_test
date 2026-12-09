# 共通レビュー用ツール

[固定保存方式](../../docs/review_artifacts.md)に従い、再利用する処理を機能別に管理する。レビュー名・ID・日付をスクリプト名に付けない。過去の専用スクリプトは今回移動せず、抽出は[移行計画](../../docs/review_artifacts_migration.md)に従う。

## 固定CADコピーと日常出力

`publish_cad.py`はGitの確定版からCAD・設定・ローカル依存を通常フォルダへコピーする。`--repo`、`--commit`、`--project`、`--dest`を指定する。ローカル限定のモデルは`--local-models`で指定する。source.jsonで対応版とハッシュを記録し、未取り込み編集を検出したら上書きしない。`--adopt`は取り込み済みコミットと現物の一致確認後に記録だけを更新する。[操作手順](../../.agents/skills/design-workspace-management/references/windows-setup.md)を参照。

日常の画像・検査結果はGit管理外の`<repo>/reports/<CASE>/`へ出す。形式・ファイル数の強制検査`check_layout.py`は廃止した。CAD品質の検査機構は維持する。未判定証跡を保護し、再生成困難な重要資料だけをGitへ残す。

## 解析・出力処理を抽出するとき

読み取り解析は入力CAD、基準版、出力先を明示引数で受ける。CADへの書込処理は別コマンドに分け、読み取り検査から呼ばない。試行用の出力は一時領域へ向け、最終出力を固定名へ集約する。特定Worktree名やレビュー名、旧reportsの相対位置への依存を残さない。

共通ツールの変更はmainで管理する。古い設計Worktreeからもmain側ツールの絶対パスを使えるようにする。設計ブランチへ管理規則一式をマージしない。使用したツールのコミットと依存版を結果に記し、正式履歴から追跡できるようにする。将来のpcb-designスキルもこの入出力契約を使用する。

## 銅箔・配線スタイルの調査

`analyze_copper_style.py --board <PCB絶対パス> --out <一時出力先> --packages <追加Python依存の場所>`をKiCad付属Pythonで実行する。KiCad 10.0.8、Shapely 2.2.0、NetworkX 3.6.1、Pillow 13.0.0で実行確認した。入力PCBを保存・再フィルせず、metrics.jsonと分析用画像を出力する。円弧配線は未対応として停止する。

検査対象は銅箔輪郭の角、中心線の途中分岐と短い45°連続曲がり、ネット別ビア、2ビアの裏面経路、保存済みGNDゾーンの形状。出力は候補一覧であり、合否や削除対象ではない。銅箔の凸角と空隙の鋭い切込みを区別する。GNDの1mm開操作には丸い角やサーマルも含まれるため、細線・半島の確定件数として扱わない。断面幅はその座標の水平/垂直値であり、全面の最小有効幅を保証しない。

ビア代替経路の直線検査は0.127mm離隔で異ネットの配線・パッド・ビアを調べるだけで、GND帰路、同一ネットパッド側面、45°での実配線、カスタムルールを保証しない。実際の撤去・修正には別途承認と検証が必要。検出候補の座標・UUID・条件はmetrics.jsonへまとめる。

画像の分析プロットとKiCadネイティブ出力を混同しない。表裏の原PDFをKiCad CLIで一時出力し、`render_review_pdf.py --front <表PDF> --back <裏PDF> --out <一時出力先> --font <フォント絶対パス>`をpypdfium2/PillowのあるPythonで実行すると、pcb_front.pngとpcb_back.pngを固定名で作成できる。裏面も上面からの投影として表示する。最終固定セットへの反映前に画像を開いて確認する。

## 検出候補の分類と画像一覧

`classify_copper_candidates.py --board <PCB> --metrics <既存metrics.json> --out <一時領域> --packages <依存ライブラリ> --assessments <分類補足JSON>`をKiCad付属Pythonで実行する。保存済み銅箔を読み、候補の断面、端子・配線・反対面参照との関係、分岐点の周囲0.01/0.05/0.10/0.25mmでの交差数を測定する。入力PCBは保存しない。最終出力は既存metrics.jsonへ集約し、検索できる画像一覧は固定名inspection.htmlに保存する。

自動分類は暫定である。`assessments`は対象PCBのSHA256、候補IDごとの分類・理由・推奨修正・追加証拠を持ち、画像と測定に基づく担当者の判断を明示して再現する。例外はユーザー承認を意味しない。断面2方向だけでは斜めのネックを否定できず、パッドの近傍だけでは正常サーマルと断定できない。全体レビューでは`--conservative`を指定し、自動分類を仮説として保持する。判断を確定できない箇所は判定保留にする。候補間の重複を除外せず、対応IDで関連付ける。

閉路・重複は全ネットで抽出する。過去版に存在したか、承認されたかは自動断定しない。閉路の過去版との照合には同じaudit_route_geometry.pyを用いる。分類用JSON、コンタクトシート、試行コードは一時領域へ出し、分類根拠と入力JSONはmetrics.json内に保持する。完成済みpcb-designスキルや自動合否判定として使わない。

`compare_pcb_state.py`は`--allow-move <Reference>`を繰り返して、承認された配置変更を指定できる。許可部品でも参照番号・値・フットプリント・パッド番号・ネット・ローカル形状は照合し、それ以外の部品は位置・向きも維持する。`footprints_and_pads_unchanged`は厳密比較として残し、許可された移動でfalseになった場合は`placement_changes`を併記する。許可リストはユーザー承認の代用ではない。

## 全基板検査の統合実行

`run_board_quality.py`は既存の3処理を組み合わせ、追加のビア中心検査と端子対経路ランキングを同じ入力へ実行する。全候補・母数・条件・ツールハッシュ・失敗・未実行項目を`metrics.json`へ、拡大図を`inspection.html`へ集約する。CADの保存やゾーン再充填は行わない。

```powershell
& <KiCad付属Pythonの絶対パス> -X utf8 <main>/tools/design_review/run_board_quality.py `
  --board <検査用コピーのPCB絶対パス> --source-commit <設計の完全SHA> `
  --packages <Shapely・NetworkX・Pillowの場所> `
  --scratch <Git管理外の中間出力先> --out <Git管理外の最終出力準備先>
```

画像を確認した分類は`--assessments <JSON>`で指定する。形式は既存分類器と共通で、`source_sha256`と`overrides`（画像IDごとの`class`、`reason`、任意の`recommended`・`evidence_add`）を使う。分類は要修正・合理的な例外・誤検出・判定保留の4種類。未指定は保留で、自動分類案は`proposed_class`へ分離する。未知のIDや入力ハッシュ不一致は停止する。補足JSONの内容はmetrics内に保存する。

追加した`audit_via_center.py`はKiCadの層別銅箔ポリゴンとドリルを用い、接触する全線分を調べる。中心端点・中心通過・中心外接触を区別し、通常の曲げから中心へ続く場合は`serial_approach_to_center`を記録する。接触候補自体は消さず、画像で確認した判断を付ける。パッド／ゾーンだけに接続するビアやGNDを自動的に未配線としない。ポリゴンの近似誤差は0.001mm、端点照合の既定許容値は0.005mm。これらは図形照合用で、製造公差ではない。自己接触する保存輪郭の解析用正規化は入力を変更せず記録する。

`audit_route_geometry.py`は従来の位置引数を維持し、任意の`--packages`を追加した。従来の迂回候補に加え、`route_paths.py`が同じ分割済みグラフから全端子対の`terminal_paths.json`を出す。パッド／ビア中心への接続距離を含む2D経路モデル、直線・45°下限、余剰長、層切替数を保存する。パッド内電流分布、ビアの厚さ方向、ゾーン経路はモデル外。未到達は電気的未接続の判定ではない。総配線長、従来のパッド内距離を除く経路長とは別値として扱う。

現在の統合検査はKiCad 10.0.8、2層、直線配線、標準円形貫通ビアを対象とする。円弧・多層・特殊ビア等は明示的に失敗する。終了コード0は検査の実行完了、2は未完了で、基板の合格を表さない。失敗時はmetricsへ失敗状態を書き、古い成功画像を表示しない。ERC/DRCはこのコマンドでは実行せず、未実行と明記する。

新規単体・CLIテストはKiCad付属Pythonへ依存ディレクトリを明示して実行する。Windowsの同梱Pythonは`PYTHONPATH`を読み込まない場合があるため、次のように指定する。

```powershell
& <KiCad付属Python> -X utf8 -c "import sys,unittest; sys.path.insert(0,r'<依存ディレクトリ>'); sys.path.insert(0,r'<main>/tools/design_review'); r=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.discover(r'<main>/tools/design_review',pattern='test_*.py')); sys.exit(not r.wasSuccessful())"
```

追加検査はユーザー提供`pcb_review_supplement.zip`の試作を踏まえて実装した。元の標準ライブラリ版を重複配置せず、実CADの形状、複数枝、通常の曲げ、失敗状態の検証を追加した。実基板での照合結果と限界は[固定履歴](../../docs/reviews/history.md#board-quality-integration)を参照。

## 隣接パッド間の充填銅箔

`run_board_quality.py` v0.2.0は`audit_pad_bridges.py`も実行する。同一フットプリント内の同一ネットで、中心間距離0.8mm以下、長方形状で長軸が平行な同列SMDパッドを対象とする。向きは座標変換で処理する。向かい合う長辺の重なり全域について、保存済みゾーンと配線・ビアの実銅箔を調べる。中央の一点だけで判断せず、隙間内の一つの銅箔領域が両長辺に接していれば橋絡候補とする。短辺の外側にある共通GNDへの合流は、この直接橋絡に含めない。

結果は`metrics.json`の`pad_bridges`へ全対象組・検査窓・隙間寸法・ゾーン単独と全銅箔の結果を保存し、`inspection.html`にも表を追加する。対象外の形状・ピッチ・ずれた端子列は対象外として扱う。異ネットの短絡、電気的接続、サーマルの品質は別検査であり、候補0件を基板合格と扱わない。未充填のPCBには保存済み充填の検査を適用できない。

単独実行には`--board <PCB> --out <JSON> --packages <依存ディレクトリ>`を指定する。`--max-pitch`の既定値は0.8mm、ポリゴン近似誤差は0.001mm。PCBの再充填・保存は行わない。

`test_pad_bridges.py`は隙間中央以外の橋絡、孤立銅箔、接触しないサーマル、短辺外の帰路を検証する。`PAD_BRIDGE_FIXTURE`へA-2の`e110bff`のPCBを指定すると、保存済みゾーンによるU1の6組を再検出し、メモリ上でゾーンを除いた対照では0組、配線橋絡を加えた対照では1組となることを確認する。既知サンプルへの一致は他基板の網羅性を保証しない。

## 候補を対応範囲に整理する

organize_review_candidates.pyは既存metricsとinspection.htmlを読み、CADハッシュに結び付けた担当者の判断・対応範囲を反映する。新しい不良検出器ではない。形状読込はaudit_via_center.load_geometryを再利用し、元の検出配列、候補ID、測定値、画像を保持する。入力CADを保存・再充填しない。

引数は--board、--metrics、--inspection、--decisions、--out。KiCad付属Pythonで上記と同じ依存ディレクトリを設定する。decisions JSONはsource_sha256、groups、全IDを一度ずつ割り当てるassignments、根拠付きoverrides、照合範囲coverageを持つ。今回の実例と全判断は固定metrics.jsonのcandidate_triage.decisionsへ埋め込むため、事例別の判断ファイルを新設しない。

分類は分析上の提案であり、例外の承認や人間の最終判定を代行しない。保留はCodexの後続調査として残せる。表裏画像や検査種別を束ねても、元の候補件数を修正済み件数へ読み替えない。HTMLは対応範囲を先頭に示し、各候補の詳細を折り畳む。ID検索とアンカーから元の画像・根拠へ戻れる。

6件の保全テストはtest_organize_review_candidates.pyで実行する。入力ハッシュ不一致、未割当・未知ID、承認済み例外の扱い、画像不足を検査する。画像の見やすさや分類の正しさを単体テストの合格だけで保証しない。

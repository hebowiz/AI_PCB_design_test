---
name: design-workspace-management
description: "Publish committed CAD to fixed ordinary human review and demonstration folders, detect unincorporated edits, and manage independent AI worktrees only when needed. Use for locating, updating or preserving human CAD workspaces."
metadata:
  version: "0.3.0"
---

# 固定CADフォルダの安全な更新

最新mainの[作業環境規約](../../../docs/design_workspaces.md)と[Windows手順](references/windows-setup.md)を使う。人間用はGit管理外の通常フォルダ`review/<CASE>/`、`human-edit/<CASE>/`。AIの並列作業・独立検証・版保護には必要なWorktreeを使い、レビューごとに枝を増やさない。

対象設計の完全SHAと承認範囲を確認する。mainのCADを最新と仮定しない。レビュー提出候補はGitへ確定してからコピーし、コピーしただけでOK・PCB同期済みと扱わない。

更新前にCADエディタを閉じ、既存コピーをsource.jsonのハッシュと照合する。変更・追加・削除があれば止め、編集を取り込んでGitへ保存する。人間にGit操作を要求せず、Codexが差分・コミット・pushを担当する。未取り込みの変更を無断破棄しない。

`tools/design_review/publish_cad.py`は確定コミットのCADと依存ファイルをコピーし、SHAとハッシュを記録する。公開不可モデルはローカル依存として保護する。人間実演の確定前後はGitで追跡し、AI実践は修正前から独立して行う。

管理更新のために設計とmainをマージせず、既存ブランチ・旧Worktree・ローカル履歴を勝手に削除しない。正式記録はmainのhistory.md、日常出力はGit管理外のreports/<CASE>/へ置く。

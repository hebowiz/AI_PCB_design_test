---
name: design-review-records
description: "Record and audit design decisions, changes, review findings and human judgments in the shared main history. Use for engineering review records; preserve technical evidence and unresolved issues without duplicate registers."
metadata:
  version: "0.3.0"
---

# 設計・変更・レビューの正式記録

最新mainの[運用規則](../../../docs/reviews/README.md)を読み、`docs/reviews/history.md`へ追記する。設計ブランチ内に別議事録を作らない。既存台帳・details・batchesは履歴資料で、二重更新や15列・連番維持を今後の必須作業にしない。

記録では指摘、調査、承認方針、実施変更、検証、人間の判定を分ける。未判定・未検証を完了へ変えず、部分OKは版と範囲を限定する。日時は自動記録し、取得方法を繰り返さない。過去の不明時刻を推測しない。

技術的な判断理由、案を変更した理由、NG・再修正・再判定、残課題は保護する。再取得可能な全座標・候補の転記は避ける。CAD・仕様・スキル・ツールをSHAまたは版で特定し、正式な設計コミットはGitHubから取得可能にする。[文章の要点](references/writing-rules.md)と[監査項目](references/audit-checklist.md)を必要時に参照する。

人間の発言、CADの事実、AIの解釈を区別する。修正実演は解釈・実践方針の承認後に独立実践へ進む。基板修正のOKとノウハウのOK、再現・応用・予防・汎用化を別に評価する。手法は`pcb-design`、編集保護は`design-workspace-management`が担当する。

日常資料は[保存規約](../../../docs/review_artifacts.md)に従いGit管理外へ上書きし、未判定証跡は保護する。正式記録だけのために新しいブランチ・レポート・IDを作らない。

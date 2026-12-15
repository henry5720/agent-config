---
name: worktree-workflow
description: 建立、沿用或清理 Git worktree、平行改碼、決定子分支是否 push 時載入。適用 Orca、Herdr、EnterWorktree 和一般 shell。
---

# Worktree 的個人規則

工具的操作方式看官方 skill；這裡決定用哪個 checkout、何時交接和清理。

## 先找目標

1. 從 Home 接到任務，先定位實際產品 repo。用 `git -C <repo> worktree list --porcelain` 核對主 checkout、分支和路徑。分類連結與舊入口可能指向同一份，先比對 realpath。
2. 一次一件事就在目前可用的分支做。平行改碼、AFK、插急件或 harness 要求隔離（例如 `--bg`）才開。已有同任務的空閒 checkout 就沿用；別人使用中的只讀，不切換它的分支。
3. 先按 repo 規則選 base 和分支名。沒規定時例如分支 `fix/123-login`、目錄名 `fix-123-login`。疊加任務明確指定起點，不把 Home 的 main 當產品的 base。

## 建立

- **Orca Native Chat 或 Orca 管理的任務**：先載入 `orca-cli`，照該版指引解析 CLI。從 Home 建立也要指定目標 repo，不能只給名稱。例：

  `ORCA worktree create --repo id:<repo-id> --name <目錄名> --branch <分支> --base-branch <ref> --json`

  用 CLI 回傳的實際分支和路徑；設定過 home-init 的產品 repo 預期落在 Home 的 `worktrees/<repo>/`。不要為了路徑不同重建或搬動。目標尚未註冊或建立結果不明時先查 Orca 和 Git，不要直接換工具重試。
- **Herdr TUI**：只有在 `HERDR_ENV=1` 且使用者指定用 Herdr 管理時，載入 `herdr` 並讀 [herdr.md](herdr.md)。只用 Herdr 跑 terminal 不代表要另建 workspace。
- **herdr-core**：只有在 hc terminal 裡才讀 `herdr-workflow` 的 core.md。
- **一般 shell**：有 `EnterWorktree` 就用它的預設位置。否則在已確認的獨立目標路徑用 `git -C <主 checkout> worktree add -b <分支> <絕對路徑> <base>`。產品 repo 優先用 Home 的 worktrees 目錄；不要把 Home 自己的副本放進 Home。

建立後核對 `git -C <回傳路徑> status -sb`。在新目錄依 repo 指示初始化，先看 setup hook 是否已執行，不重複安裝。新 checkout 沒有被忽略的 node_modules 等依賴；依 lockfile 用 pnpm install --frozen-lockfile、npm ci 或 uv sync 等適用指令。回報工具、實際分支、路徑和驗證結果。

## 交接和清理

- 子分支只在換裝置、交接、過夜或使用者要求時 push。合併當天確認無人使用再依 repo 規則處理遠端子分支；不要把刪分支和移除 worktree 綁在一起。
- 使用者要求收尾時逐個盤點。只有 PR 已合併、沒有額外未推的 commit、乾淨、未鎖定、沒有 Agent、pane 或服務使用的 linked worktree 才能移除。本機專用分支（如 local/*）保留；狀態不明或有改動就列出詢問。
- 用原建立工具收：Orca 依 orca-cli 確認精確 selector，Herdr 見 [herdr.md](herdr.md)，一般 Git 用 `git -C <主 checkout> worktree remove <path>`。不能只看 Orca 側欄推斷建立者。收完再核對 worktree 清單。
- 另有刪分支要求才用 `git branch -d`。squash merge 若判不出來，核對 PR head、合併 commit、相關檔案差異與後續 commit，沒有明確同意不強刪。

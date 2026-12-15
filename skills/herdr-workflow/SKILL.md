---
name: herdr-workflow
description: 在 Herdr TUI 或 herdr-core terminal 內跑長時間、跨工作目錄或需要人接手的指令，或啟動、重啟 Windows 的 Herdr server 時載入。
---

# Herdr 的個人用法

官方 `herdr` skill 管 CLI。平常把 Herdr 當 tmux，保留開發服務、測試和 logs。Git worktree 的選擇與清理看 `worktree-workflow`。

- **TUI**（`HERDR_ENV=1`）：操作前載入官方 `herdr`。跨目錄、長時間或要人接手的工作照 [hitl.md](hitl.md)。遠端主機上的人工操作可以開有標籤的 workspace。
- **手機或平板**（沒有 `HERDR_ENV`、有 `HC_TERMINAL_ID`）：只在這個環境讀 [core.md](core.md)。它和 TUI 不共用 terminal。
- **其他環境**：不控制 Herdr pane。Orca Native Chat 要操作 Orca Terminal 時載入 `orca-cli`。
- **Windows 主機**：桌面操作、連線被拒或啟停 Herdr server 前讀 [server.md](server.md)。

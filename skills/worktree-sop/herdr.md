# Herdr TUI 的 worktree

從主 checkout（不是 linked worktree）建立：

```sh
herdr worktree create --cwd <主 checkout> --branch <分支> --base <ref> --label <名稱> --path "<Home 絕對路徑>/worktrees/<repo 名稱>/<目錄名>" --no-focus
```

- Home 下的產品 repo 使用上述共用位置。先以 realpath 確認主 checkout，分支名的 `/` 換成 `-` 作目錄名，目標已存在先停。Home 本身、Home 以外的 repo 或尚未初始化 Home 時，省略 `--path`，保留 Herdr 預設。既有工作不搬動。權限不足時回報原路徑與錯誤，不自行換位置。
- 用回傳的 .worktree.path。Claude Code 可用 EnterWorktree --path 進入；如果已在其他 worktree 或超出啟動目錄而不接受，直接用絕對路徑操作，不切換別人的 HEAD。
- 依 SKILL.md 的清理條件確認後，用 herdr worktree remove --workspace <id>。只移除確認過的 workspace，不移除整組。

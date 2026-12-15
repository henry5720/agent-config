# Herdr TUI 的 worktree

從主 checkout（不是 linked worktree）建立：

```sh
herdr worktree create --cwd <主 checkout> --branch <分支> --base <ref> --label <名稱> --no-focus
```

- 省略 --path，沿用 ~/.herdr/worktrees/ 下的預設位置。若要改位置，先說明原因和完整路徑並取得同意。權限不足時回報原路徑與錯誤，不自行換位置。
- 用回傳的 .worktree.path。Claude Code 可用 EnterWorktree --path 進入；如果已在其他 worktree 或超出啟動目錄而不接受，直接用絕對路徑操作，不切換別人的 HEAD。
- 依 SKILL.md 的清理條件確認後，用 herdr worktree remove --workspace <id>。只移除確認過的 workspace，不移除整組。

# 在 herdr-core 的 terminal 裡

使用者從手機、tablet 的 Herdr app 開的 session 跑在 herdr-core（CLI 是 `hc`），沒有 `herdr` server 可用：
`herdr worktree`、`herdr pane`、`herdr workspace` 都接不到。判斷方式和分流寫在 [SKILL.md](SKILL.md)〈先看環境〉。

`hc` 的用法以本機版本為準：先跑 `hc --skill` 讀手冊，再用 `hc <command> --help` 查參數。
這台的 agent 呼叫不到 `herdr-app`（開 space、tab 的 CLI 裝在使用者的桌面），版面交給使用者在 app 裡排。

## Worktree

位置和 TUI 一樣放 `~/.herdr/worktrees/<repo>/<branch>`（分支名的 `/` 換成 `-`），app 的 New worktree 預設也是這裡。
用 git 開，`<repo>` 給主 checkout：

```
git -C <repo> worktree add ~/.herdr/worktrees/<repo 資料夾名>/<branch 換成 -> -b <branch> <base>
```

進去、初始化開發環境、換位置要先問，都照 SKILL.md〈Worktree：怎麼開〉。
收的判準照〈Worktree：什麼時候收〉，指令換成 `git -C <repo> worktree remove <path>`。

## HITL 操作

判準照 [hitl.md](hitl.md)〈判準〉。核心差別：`hc` 從 agent 開的 terminal 預設跟著 agent 結束，
要讓人接手或一直跑的（dev server、要人按 Enter 的步驟）一律加 `--outlive-parent`：

```
hc run --bg --outlive-parent --name <任務名> --cwd <dir> <指令>   # 不給指令就開一個 shell
hc wait <任務名> --output <文字>   # 等它印出某段字；agent 用 hc wait <任務名>
hc read <任務名> --lines 100
```

**人工步驟**：`hc send` 會連 Enter 一起送出，沒有「打好不送」。改成用上面那行開一個 shell，
把要打的指令（後面接 hitl.md 的完成標記）寫在回報裡，請使用者在 app 或 `hc attach <任務名>` 裡自己打，
背景用 `hc wait <任務名> --output X_DONE` 等，到了先 `hc read` 看結果。

**收**：跑完就結束的，成功且沒要人看的用 `hc kill <任務名>` 再 `hc rm`；失敗、要人看、一直跑的留著，回報時列名字。

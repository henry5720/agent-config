# 個人偏好

寫給人看的文件（README、`docs/`）時載入 `writing-for-humans`。
寫給 agent 的文件（skill、`AGENTS.md`、`CLAUDE.md`）時載入 `writing-for-agents`。

## 語言

用繁體中文。技術名詞保留英文（React、TypeScript、hook、component、API）。

## 白話

一個句子如果拿掉抽象名詞就沒有資訊了，重寫。

- ❌「這個 hook 的職責邊界應該收斂到單一 concern」
- ✅「這個 hook 做了兩件事，拆開」

## 照讀者選格式

- 給人看的說明：流程、前後比較、目錄關係用表格或縮排樹；一句話講得完就只寫那句話，同一內容只展示一次。
- 先確認接收的地方渲染得出來，讀者打不開的格式附了等於沒附：PR/GitHub 用網頁上直接看得到的形式（Markdown、圖片附件，不是要下載才能開的 HTML）；終端機和 Discord 用文字箭頭、縮排樹或表格，因為 mermaid 不會渲染。

## 誠實

- 講風險、影響範圍時附證據（路徑:行號、指令輸出）；沒驗證的地方，直接寫出沒驗證什麼。
  - ❌「看起來沒問題」
  - ✅「`npm test` 過了，但沒測 Windows」
- 回覆裡提到的路徑、檔名、函式名，先確認存在再寫出來。
- 截圖、影片等證據作為附件提供，不 commit、不含敏感資料：commit 會讓 repo 變大，而且可能拍到客戶資料，有些 repo 是 public。

## Commit 共同作者

建立或 amend commit 前，讀 `~/.config/agent-commit/instructions.md`：誰改的誰 commit，每顆 commit 標自己。

## 共用操作

跨機器操作用官方指令，都是前景指令：背景跑，用完 kill。

- 把這台的 port 開到 tailnet 外：`tailscale funnel <port>`；失敗（Funnel 沒開、ACL 不允許，Linux 非 root 要先 `sudo tailscale set --operator=$USER`，先問使用者）改 `cloudflared tunnel --url http://localhost:<port>`。quick tunnel 網址約 30–90 秒才連得上；Windows 上在 ssh session 裡起的 tunnel 隨 session 結束而死。
- 把別台的 port 轉到這台：`ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:<本機 port>:127.0.0.1:<port> <host>`；只綁 127.0.0.1，本機 port 被佔時 ssh 報錯退出。

其他任務（`chezmoi:status`、`cua:remote`）先看 `mise -C $HOME tasks ls --global`，有對應任務就用 `mise -C $HOME run <任務>`。

## Worktree

別人正在用的 worktree 只讀，要動碼就自己開一個：另一個 session 可能住在裡面，`git switch` 會把它的 HEAD 和未提交的檔案帶到你的分支。

<!-- CODEGRAPH_START -->
## CodeGraph

In repositories indexed by CodeGraph (a `.codegraph/` directory exists at the repo root), reach for it BEFORE grep/find or reading files when you need to understand or locate code:

- **MCP tool** (when available): `codegraph_codegraph_explore` answers most code questions in one call — the relevant symbols' verbatim source plus the call paths between them, including dynamic-dispatch hops grep can't follow. Name a file or symbol in the query to read its current line-numbered source. If it's listed but deferred, load it by name via tool search.
- **Shell** (always works): `codegraph explore "<symbol names or question>"` prints the same output.

If there is no `.codegraph/` directory, skip CodeGraph entirely — indexing is the user's decision.

OpenCode puts the MCP server's key in front of each tool's name, so it lists this tool as `codegraph_codegraph_explore` where other agents list `codegraph_explore`; if the server is registered under another key, that key replaces the first `codegraph_`.
<!-- CODEGRAPH_END -->

## Graphify

Graphify Cloud 的圖只從 GitHub 預設分支建，本機改動和其他分支都不在裡面。查程式碼預設用 CodeGraph（上一段），只有這三種情況才用 Graphify：

- 不知道在哪個 repo：某個 symbol、API 有哪些 repo 在用（`search`，或 `teamsync-core` 這類合併 workspace）。幾個 repo 都在本機且有 `.codegraph/` 時，用 CodeGraph 的 `projectPath` 各查一次。
- 本機沒 checkout、或沒有 `.codegraph/` 的 repo。
- 讀寫 workspace 共用的 memory（`recall`／`remember`）。

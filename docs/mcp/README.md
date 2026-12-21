# MCP：四個 client 共用一份

MCP 是讓 agent 連到外部服務的通道 —— 查文件、開瀏覽器、讀 Slack、連資料庫。**跟 skill 是兩回事**：
skill 是步驟說明（純文字），MCP 是真的能對外做事的工具。也是可選的，想接什麼再裝什麼。

指令（加、同步）看 [skillshare 官方文件](https://skillshare.runkids.cc)，跨機器看 [skills/〈跨機器〉](../skills/README.md#跨機器)，這份不重寫。

## 誰寫哪一段

**不同 client 不會共用 MCP 設定。** Claude 裝過的 MCP，OpenCode 不會自動載入 —— 跟 skill 不同，
不要因為 OpenCode 讀得到 `~/.claude/skills/` 就以為它也讀 Claude 的 MCP。所以同一份清單
由 skillshare 分別寫進四邊：

```mermaid
flowchart LR
  Y["mcp.yaml<br/>（這個 repo）"] -- "skillshare sync mcp -g<br/>只動自己寫的條目" --> F
  D["dotfiles（chezmoi）"] -- "modify_：provider 等其他 key" --> F
  subgraph F["四個 client 的設定檔"]
    C["~/.claude.json<br/>mcpServers"]
    X["~/.codex/config.toml<br/>[mcp_servers.*]"]
    O["~/.config/opencode/opencode.json<br/>mcp"]
    P["~/.pi/agent/mcp.json<br/>mcpServers"]
  end
```

同一個檔案兩邊都會寫，但不搶同一個 key：skillshare 只動 MCP 條目，dotfiles 的 `modify_`
只管 provider 等其他 key、MCP 那段原樣留著。**dotfiles 不再寫任何 MCP 條目。**

client 專屬的欄位 skillshare 不寫。例如 Codex 的 `startup_timeout_sec`：啟動逾時就在
`~/.codex/config.toml` 那個 table 手動補，skillshare 會保留它。

## API key

`mcp.yaml` 只寫 `fromEnv: CONTEXT7_API_KEY`、`bearerToken: {fromEnv: GRAPHIFY_API_KEY}`，各 client 設定裡留的也只是參照。
值由 dotfiles export（chezmoi 渲染成 `~/.config/zsh/env.zsh`，再由 `.zshrc` 載入），所以 **agent 要從 zsh 開起來才讀得到**。
沒填 key，context7 就走匿名額度；graphify 沒有 key 就連不上。

## sync mcp 撞到衝突

skillshare 遇到不是它寫的同名條目會**整批停下**（`existing entry is not managed`），什麼都不寫。

```bash
skillshare sync mcp -g --dry-run                # 先看 conflict 清單
```

逐一決定：

- **照 `mcp.yaml` 的版本**：刪掉 client 裡那條（例如 `claude mcp remove <名字> -s user`）再 sync，
  或在 dashboard 按 **Replace with source**
- **收進 agent-config**：`skillshare mcp import <名字> --from <client>`，再 push
- **跟 `mcp.yaml` 一模一樣**：不會衝突（列為 `unchanged`），但 skillshare 不會認領，之後從
  `mcp.yaml` 拿掉也不會刪。要它接手一樣用 `mcp import`

OpenCode 同時有 `opencode.json` 和只含 `$schema` 的空殼 `opencode.jsonc` 時，sync 會直接拒絕
（`all exist; consolidate them into one file`）。確認空殼只有 `$schema` 就刪掉。

## 從舊版 dotfiles 升上來的機器

舊版 chezmoi 寫過的 MCP 條目，skillshare 會當成「不是它的」，撞到[〈sync mcp 撞到衝突〉](#sync-mcp-撞到衝突)那種停下。依來源處理：

| 條目從哪來 | 怎麼處理 |
|---|---|
| 舊版 chezmoi 寫的 | `chezmoi apply` 時 dotfiles 的 [`run_once_after_remove-chezmoi-mcp.py.tmpl`](https://github.com/henry5720/dotfiles/blob/main/home/.chezmoiscripts/run_once_after_remove-chezmoi-mcp.py.tmpl) 自動刪掉：Claude 的 chrome-devtools；Codex 的 chrome-devtools、codegraph、context7；OpenCode 的 chrome-devtools、codegraph。只刪跟舊版內容一字不差的，Codex 的 context7 例外（key 是各台自己的值，只比對 url 與欄位）。刪掉時會印出來 |
| 舊版 chezmoi 放的 skill | `~/.codex/skills/`、`~/.config/opencode/skills/` 底下的 `company-imagegen-fallback`（已停用刪除）由 dotfiles 的 `.chezmoiremove` 在 `chezmoi apply` 時刪掉 |
| 手動加的（`claude mcp add`、`codegraph install`）、OpenCode 的空殼 `opencode.jsonc` | 見[〈sync mcp 撞到衝突〉](#sync-mcp-撞到衝突) |

順序：

```
chezmoi update → skillshare sync mcp -g --dry-run → 處理 conflict → skillshare sync mcp -g
```

## 個別 server 的細節

現在裝了哪些跑 `skillshare mcp list`，這裡不列清單（會過時）。有坑要記的：

| server | 看哪 |
|---|---|
| windows-mcp | `windows-mcp-hosts mcp`：單筆 gateway、host／local 互斥，見 [windows-sop](../../skills/windows-sop/SKILL.md)；CUA 不混成這筆 MCP，舊入口停用說明見 [停用說明](../skills/device-access.md) |
| chrome-devtools | dotfiles 的[瀏覽器](https://github.com/henry5720/dotfiles/blob/main/docs/how-to/remote-access/browser.md)：9222 上要先有 Chrome（headless 或使用者的獨立 profile）；版本釘在 `mcp.yaml` |
| codegraph | dotfiles 的 [codegraph.md](https://github.com/henry5720/dotfiles/blob/main/docs/tools/codegraph.md)：CLI 安裝、索引、worktree 與 git hook 都由 dotfiles 管；跟 Graphify 怎麼分見 [graphify.md 的〈跟 codegraph 差在哪〉](graphify.md#跟-codegraph-差在哪) |
| discord | [discord.md](discord.md)：建 bot、token 存進 chezmoi、只開訊息工具 |
| graphify | [graphify.md](graphify.md)：跟 codegraph 的差別、網頁要用帳號登入、換 key 後 401 |

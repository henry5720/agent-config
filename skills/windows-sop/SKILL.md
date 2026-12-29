---
name: windows-sop
description: 讓 agent 操作一台 Windows：指令走 shell，GUI（截圖、點擊、打字）才用那台現有的 computer use 工具（windows-mcp、Cua…）。要在某台 Windows 跑指令或操作 GUI app、起或收 windows-mcp server 或 Cua Driver、設定接別台 Windows 的 MCP 時使用。不處理：瀏覽器（用 browser-sop）、開公網網址（用 `tailscale funnel`／`cloudflared tunnel`）。
---

# windows-sop

Windows-MCP、Cua 的工具清單與選項由它們自己的文件管；這份只寫使用者的偏好：選路順序（shell、herdr pane、computer use）和別台 Windows 的連線流程。

**shell 優先**：照這個順序，前一個做不到才往下：

1. **shell**：讀檔、跑指令、查系統狀態。同一台用 PowerShell，別台用 `ssh <host>`。
   繁中 Windows 的 PowerShell（5.1 和 7 都是）用 Big5 讀外部程式的輸出。程式輸出 UTF-8 時（多數新 CLI），script 開頭加這行，不然中文變亂碼、JSON 解析失敗。`.ps1` 內容只用 ASCII，有中文就存成 UTF-8 with BOM，不然 5.1 會讀錯：

   ```powershell
   [Console]::OutputEncoding = [Text.Encoding]::UTF8; $OutputEncoding = New-Object Text.UTF8Encoding $false
   ```

   ssh 進去預設是 cmd，herdr pane 是 PowerShell。指令含 `$`、引號或 `|` 就寫成 `.ps1`、scp 過去，用 `powershell -NoProfile -ExecutionPolicy Bypass -File <路徑>` 跑。
2. **那台 herdr 的 pane**：指令要一般權限或登入的桌面時用。ssh 進 Windows 是 elevated、session 0，常見症狀是存取被拒、「未受信任的掛接點」、找不到其實裝了的程式。
   先照 `herdr-sop` 的 server.md 確認 herdr server 的 `SessionId` ≥ 1，再從 agent 這台跑：

   ```bash
   ssh -n <host> "herdr workspace create --label <任務名> --no-focus"   # 回傳 .result.root_pane.pane_id
   ssh -n <host> "herdr pane run <pane> \"<指令>\""
   ssh -n <host> "herdr pane read <pane>"
   ```

   輸出超過一個畫面時，在 `.ps1` 裡用 `Set-Content -Encoding UTF8` 寫檔，再 `ssh -n <host> "type <檔案>"` 讀；在 pane 用 `>` 導出的檔會是亂碼。
   做完 `herdr workspace close` 自己開的那個。
3. **computer use 工具**：要看畫面，或要點擊、打字。

## 選 computer use 工具

使用者指定了工具就照用。沒指定工具時**預設 Cua**：那台裝了 Cua Driver 就用它（從 Linux 還要那台有 herdr），連看畫面、列視窗也一樣；沒裝才用 windows-mcp。windows-mcp 已經連著不算改用它的理由。裝置沒指定或有歧義先問。每種都要確認該裝置的登入桌面 session，local 本機選路不代表桌面條件已滿足。

| 工具 | 怎麼知道能用 | 適合 | 怎麼用 |
|---|---|---|---|
| Cua（預設） | Linux 跑 `mise -C $HOME run cua:remote <host> ps`：exit 127 是沒裝 Driver 或沒有 herdr，印 `not running` 是有裝、沒起。那台桌面跑 `cua-driver status`。起好後再驗 call | 看畫面、列視窗、點擊、打字；背景操作須實際驗證，不以版本存在當成功 | [cua.md](cua.md) |
| windows-mcp | 本機 stdio／既有 host 連線已配置，再驗協定與桌面；列得到不等於 ready | 那台沒有 Cua，或使用者指定 | [下一節](#windows-mcp) |

選好的工具故障、權限不足或使用者擋下來時停，回報失敗與未驗範圍；要換服務先請使用者決定。都沒裝時問使用者，不自動安裝。CUA 原生 local transport 尚未提供，不能把它當 Windows-MCP 的本機路徑。

新增或換掉一種工具：改這張表，細節放自己的一份 `.md`。要從別台起、收時，加入控制端私人 `services.yaml`；公開的格式範例在 [services.example.yaml](services.example.yaml)，用 `windows-mcp-hosts config check` 驗；部署方式看 dotfiles 的[部署遠端工具的私人配置](https://github.com/henry5720/dotfiles/blob/main/docs/how-to/remote-access/configuration.md)。配置路徑、環境變數、state 和 task 仍叫 `remote-access`，刻意不改名：要遷移每台的私人設定與排程，沒有好處。

不管哪種，〈[操作時](#操作時)〉都適用。

## windows-mcp

先看 agent 在哪：

- **同一台**（原生 Windows，或有 Windows interop 的 WSL）→ 用 `windows-mcp` 工具帶 `local:true`，依已配置的 native／WSL stdio，不起 HTTP server、不讀 remote key。`host` 仍是 SSH alias；新入口不按 alias／hostname 猜本機。stdio 可用與登入桌面 session 另驗。
- **別台，ssh 得到那台**（tailnet 內）→ [別台的 agent](#別台的-agent)。
- **別台，ssh 不到**（agent 在 tailnet 外，要開 Funnel、quick tunnel）→ 照 [reference.md〈ssh 不到那台：手動起 server〉](reference.md#ssh-不到那台手動起-server)起 server，再照 [tailnet-outside.md](tailnet-outside.md) 開公開網址。

`up` 的錯誤訊息和 server 本身的坑（400、307、session）看 [reference.md](reference.md)。

### 第一次安裝

Windows-MCP 是第三方開源專案（[CursorTouch/Windows-MCP](https://github.com/CursorTouch/Windows-MCP)），工具清單和選項以它的 README 為準。安裝交給使用者：裝了 dotfiles 的 Windows 主機在 PowerShell 打 `tools` 勾 windows-mcp 再 apply（mise 裝）；沒裝 dotfiles 的照 Windows-MCP 的 README 裝。CLI 先找 mise 的 shim `%LOCALAPPDATA%\mise\shims\windows-mcp.exe`、再找 PATH。

完成條件：使用者在新開的 PowerShell 跑 `windows-mcp --help` 有輸出。

只用需要時才開的方式。`windows-mcp install` 會建登入時自動啟動的 scheduled task，這裡用不到。

### 別台的 agent

在 agent 這台跑 `scripts/windows-mcp-hosts`（`up`、`ps`、`down`、`key`，參數看 `--help`，起、收的流程寫在 `up`、`down` 的說明）。那台 Windows 只要有 windows-mcp、ssh、tailscale，不用有 skill 目錄。服務名是 `windows-mcp`。第一次在那台建常駐 task 要加 `--create-task`，task 會一直留著，先問使用者；客戶機器在 services.yaml 設 `keep: false`，不加 `--create-task`。沒帶 host 的 `ps`、`key rotate` 會連到 `~/.local/state/remote-access/connected` 記的每一台：裡面有客戶機器時先問，或只查一台。這支只補 windows-mcp 自己的：

- **key**：agent 這台第一次用先跑 `windows-mcp-hosts key init`（key 存在 `~/.config/windows-mcp/auth.env`）。key 由 CLI 產生、經 sftp 送過去，你和使用者都不用看到或搬它。客戶機器用另一個變數（`--key-env`），不跟自己的機器共用。
- **起好之後**：用 `windows-mcp` 的工具、`host` 帶那台，先跑 `Screenshot`。session 裡的 `windows-mcp` 只有 `list_hosts` 時打 `/mcp` 重連一次。
- **同時接幾台都可以**，全部用同一筆 `windows-mcp`，每次呼叫帶 `host` 分台；`list_hosts` 看接著哪幾台（會連到每一台，有客戶機器時先問）；只看一台用 `windows-mcp-hosts ps windows-mcp <host>`。
- **key 要作廢**（用聊天訊息交過、懷疑外洩）：`windows-mcp-hosts key rotate`。
- **`找不到 windows-mcp`**：照〈第一次安裝〉。

#### 客戶端設定

- **MCP 設定只有一筆** `windows-mcp`（`mcp.yaml`，`windows-mcp-hosts mcp windows-mcp`），所有已配置連線共用，加 host 不改它。remote 每次呼叫從 auth.env 讀 key，`key init`、`rotate` 完不用重開 session；local stdio 不讀 remote key。
- **收舊設定**：之前用 `claude mcp add` 加過的 local scope 設定（key 原文在裡面），等新的那筆驗證過（`/mcp` 看得到 tools）後，用 `claude mcp remove <名字> -s local` 收掉，再 `windows-mcp-hosts key rotate`。

## 操作時

- **登入、輸入帳密或驗證碼**：帳密不經過 agent，交給使用者自己在那台輸入。
- **測試開的視窗**：使用者說要關才關，裡面可能有沒存的東西。
- **改那台的東西**（registry、系統設定、使用者的檔案、停程式或服務）：不管走 ssh、pane 還是 computer use 工具，都要使用者同意。自己放的暫存腳本不算，用完刪掉。
- **windows-mcp 的 `PowerShell`、`Registry`、`FileSystem` 寫入**：要使用者同意才用。
- **客戶的機器**：走哪條路都一樣，每次跑指令前先問；使用者事先說好的範圍除外。
- **有 RPA 在跑的機器**：會影響它操作的指令也不跑。

使用者在那台旁邊、或用遠端桌面看著 agent 操作時，再加：

- **輸入輪流**：同一時間只有一方動滑鼠鍵盤。使用者要動手時先停下，等使用者說好再繼續。CUA 的指定視窗背景操作只有在該版本／工具明確支援且驗證不干擾時才走；仍避開使用者正在用的視窗，不能把 locator／版本成功當成背景操作已通過。
- **RPA 類程式在跑時**，agent 只截圖，不點擊、不打字。例外：在測試 VM 上，測試本身要製造的干擾（搶前景、點別的視窗、放測試檔）由你用 computer use 工具做，不請使用者去點；正式主機、要輸入帳密的步驟仍交給使用者。
- **每次都要使用者同意**：寫入外部系統（例如存檔、送單）、`PowerShell`、`FileSystem` 寫入。同意一次只算那一次。

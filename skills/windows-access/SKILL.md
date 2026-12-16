---
name: windows-access
description: 讓 agent 操作一台 Windows：指令走 shell，GUI（截圖、點擊、打字）才用那台現有的 computer use 工具（windows-mcp、Cua…）。要在某台 Windows 跑指令或操作 GUI app、起或收 windows-mcp server、設定接別台 Windows 的 MCP 時使用。
---

# windows-access

**shell 優先**：照這個順序，前一個做不到才往下：

1. **shell**：讀檔、跑指令、查系統狀態。同一台用 PowerShell，別台用 `ssh <host>`。
   繁中 Windows 的 PowerShell（5.1 和 7 都是）用 Big5 讀外部程式的輸出。程式輸出 UTF-8 時（多數新 CLI），script 開頭加這行，不然中文變亂碼、JSON 解析失敗。`.ps1` 內容只用 ASCII，有中文就存成 UTF-8 with BOM，不然 5.1 會讀錯：

   ```powershell
   [Console]::OutputEncoding = [Text.Encoding]::UTF8; $OutputEncoding = New-Object Text.UTF8Encoding $false
   ```

   ssh 進去預設是 cmd，herdr pane 是 PowerShell。指令含 `$`、引號或 `|` 就寫成 `.ps1`、scp 過去，用 `powershell -NoProfile -ExecutionPolicy Bypass -File <路徑>` 跑。
2. **那台 herdr 的 pane**：指令要一般權限或登入的桌面時用。ssh 進 Windows 是 elevated、session 0，常見症狀是存取被拒、「未受信任的掛接點」、找不到其實裝了的程式。
   先照 `herdr-workflow` 的 server.md 確認 herdr server 的 `SessionId` ≥ 1，再從 agent 這台跑：

   ```bash
   ssh -n <host> "herdr workspace create --label <任務名> --no-focus"   # 回傳 .result.root_pane.pane_id
   ssh -n <host> "herdr pane run <pane> \"<指令>\""
   ssh -n <host> "herdr pane read <pane>"
   ```

   輸出超過一個畫面時，在 `.ps1` 裡用 `Set-Content -Encoding UTF8` 寫檔，再 `ssh -n <host> "type <檔案>"` 讀；在 pane 用 `>` 導出的檔會是亂碼。
   做完 `herdr workspace close` 自己開的那個。
3. **computer use 工具**：要看畫面，或要點擊、打字。

## 選 computer use 工具

用那台現在就能用的，自己挑；session 裡有別的 computer use 工具、操作得到那台時也可以用。每種都要跑在使用者登入的桌面 session 裡。

| 工具 | 怎麼知道能用 | 適合 | 怎麼用 |
|---|---|---|---|
| windows-mcp | `list_hosts` 列得到那台，或那台裝了 `windows-mcp` | 直接當 MCP 工具呼叫；沒有別的條件時用它 | [下一節](#windows-mcp) |
| Cua | 那台有 `%LOCALAPPDATA%\Programs\Cua\cua-driver\bin\cua-driver.exe` | 使用者正在用那台：背景操作，不搶滑鼠和焦點 | [cua.md](cua.md) |

工具本身故障（起不來、讀不到視窗）才換另一種，回報時寫哪種為什麼失敗；被權限或使用者擋下來時停，問使用者。都沒裝時問使用者要裝哪種。

新增或換掉一種工具：改這張表，細節放自己的一份 `.md`。要從別台起、收時，照 remote-access 的配置說明加入控制端私人 `services.yaml`；公開的格式範例在 [services.example.yaml](../remote-access/services.example.yaml)。

不管哪種，〈[操作時](#操作時)〉都適用。

## windows-mcp

先看 agent 在哪：

- **同一台**（那台 WSL 裡的 Claude Code、Codex）→ 直接用 skillshare `mcp.yaml` 裡的 `windows-mcp`，`host` 填這台的 Host（`list_hosts` 列成 `local`）。它自動走本機 stdio，不起 HTTP server、不用 key、不用連線。
- **別台，ssh 得到那台**（tailnet 內）→ [別台的 agent](#別台的-agent)。
- **別台，ssh 不到**（agent 在 tailnet 外，要開 Funnel、quick tunnel）→ 照 [reference.md〈ssh 不到那台：手動起 server〉](reference.md#ssh-不到那台手動起-server)。

server 本身的坑（400、307、session）看 [reference.md](reference.md)；連線的坑看 `remote-access` 的 reference.md。

### 第一次安裝

Windows-MCP 是第三方開源專案（[CursorTouch/Windows-MCP](https://github.com/CursorTouch/Windows-MCP)），工具清單和選項以它的 README 為準。安裝交給使用者：裝了 dotfiles 的 Windows 主機在 PowerShell 打 `tools` 勾 windows-mcp 再 apply（mise 裝）；沒裝 dotfiles 的照 Windows-MCP 的 README 裝。CLI 先找 mise 的 shim `%LOCALAPPDATA%\mise\shims\windows-mcp.exe`、再找 PATH。

完成條件：使用者在新開的 PowerShell 跑 `windows-mcp --help` 有輸出。

只用需要時才開的方式。`windows-mcp install` 會建登入時自動啟動的 scheduled task，這裡用不到。

### 別台的 agent

在 agent 這台照 `remote-access`〈服務定義（up／ps／down）〉跑 CLI。那台 Windows 只要有 windows-mcp、ssh、tailscale，不用有 skill 目錄。服務名是 `windows-mcp`；先問使用者的情況（第一次 `--create-task`、客戶機器）和報錯怎麼處理都在那裡。這支只補 windows-mcp 自己的：

- **key**：agent 這台第一次用先跑 `remote-access key init`（key 存在 `~/.config/windows-mcp/auth.env`）。key 由 CLI 產生、經 sftp 送過去，你和使用者都不用看到或搬它。客戶機器用另一個變數（`--key-env`），不跟自己的機器共用。
- **起好之後**：用 `windows-mcp` 的工具、`host` 帶那台，先跑 `Screenshot`。session 裡的 `windows-mcp` 只有 `list_hosts` 時打 `/mcp` 重連一次。
- **同時接幾台都可以**，全部用同一筆 `windows-mcp`，每次呼叫帶 `host` 分台；`list_hosts` 看接著哪幾台（會連到每一台，有客戶機器時先問）；只看一台用 `remote-access ps windows-mcp <host>`。
- **key 要作廢**（用聊天訊息交過、懷疑外洩）：`remote-access key rotate`。
- **`找不到 windows-mcp`**：照〈第一次安裝〉。

#### 客戶端設定

- **MCP 設定只有一筆** `windows-mcp`（`mcp.yaml`，`remote-access mcp windows-mcp`），所有機器共用，加機器不改它。`remote-access mcp` 每次呼叫從 auth.env 讀 key，`key init`、`rotate` 完不用重開 session。
- **收舊設定**：之前用 `claude mcp add` 加過的 local scope 設定（key 原文在裡面），等新的那筆驗證過（`/mcp` 看得到 tools）後，用 `claude mcp remove <名字> -s local` 收掉，再 `remote-access key rotate`。

## 操作時

- **登入、輸入帳密或驗證碼**：帳密不經過 agent，交給使用者自己在那台輸入。
- **測試開的視窗**：使用者說要關才關，裡面可能有沒存的東西。
- **改那台的東西**（registry、系統設定、使用者的檔案、停程式或服務）：不管走 ssh、pane 還是 computer use 工具，都要使用者同意。自己放的暫存腳本不算，用完刪掉。
- **windows-mcp 的 `PowerShell`、`Registry`、`FileSystem` 寫入**：要使用者同意才用。
- **客戶的機器**：走哪條路都一樣，每次跑指令前先問；使用者事先說好的範圍除外。
- **有 RPA 在跑的機器**：會影響它操作的指令也不跑。

使用者在那台旁邊、或用遠端桌面看著 agent 操作時，再加：

- **輸入輪流**：同一時間只有一方動滑鼠鍵盤。使用者要動手時先停下，等使用者說好再繼續。Cua 用 `element_token` 的背景點擊不動滑鼠和焦點，不受這條限制，但避開使用者正在用的視窗。
- **RPA 類程式在跑時**，agent 只截圖，不點擊、不打字。
- **每次都要使用者同意**：寫入外部系統（例如存檔、送單）、`PowerShell`、`FileSystem` 寫入。同意一次只算那一次。

# 裝置入口：從舊 remote-access 切到 device-access

這份只說明入口遷移。agent 的選機／選服務步驟與命令保留在 [device-access skill](../../skills/device-access/SKILL.md)；配置欄位看 [services.example.yaml](../../skills/remote-access/services.example.yaml)，不另抄一份參數。

## 哪些變、哪些不變

| 項目 | 新入口 | 保留的部分 |
|---|---|---|
| MCP server key | 仍叫 windows-mcp，command 改 windows-mcp-hosts（#206 起，gateway 搬到 windows-sop） | 同一筆 gateway、原上游工具與 host 欄位 |
| 每次選機 | host 或 local:true，缺失／雙填不執行 | host 永遠是 SSH alias，真的 alias local 也不改意義 |
| 舊命令 | remote-access 仍可用 | 僅舊入口保留唯一 host 可省略與 WSL hostname shortcut |
| 配置／state／key／task | 沒有搬家 | 沿用既有私人 services.yaml 與連線記錄 |
| SSH／Funnel／quick tunnel | 留在 remote-access | 不把非裝置連線命令整包改名 |
| CUA | 先用 mise 全域任務 `cua:remote` 和官方 `cua-driver`（見下節）；`--local` 已 Deprecated | 舊 remote CLI 行為不變；不是 MCP／代理；離線配置有效不代表 ready或GUI驗收 |

## 更新順序與確認點

1. 先更新支援 native 配置的 consumer，再處理 Windows launcher／服務配置。舊 consumer 會拒絕新欄位；不要先部署新配置讓舊程式讀取。
2. Windows launcher 必須引用 source 的 Python entry 與唯一 requirements 檔，不靠 Unix shebang、WSL Bash 或當前 cwd。具體部署由 dotfiles 的 [Windows-MCP 說明](https://github.com/henry5720/dotfiles/blob/main/docs/how-to/remote-access/windows-mcp.md) 與配對版本負責，不在 client JSON 手改補丁。
3. 依 skill 的 config check 驗格式；再走 Skillshare 的 MCP dry-run／sync 流程，見 [MCP 說明](../mcp/README.md)。這些是**由獲准操作者執行的遷移**，入口不會自動 sync 或覆寫私人配置。
4. 檢查生成的 server key 仍是 windows-mcp、entry 是 device-access；舊 remote-access launcher 仍可解析。原生 Windows 的 source 在部署所選的 APPDATA skillshare root，不能指向 Unix .config/skillshare。
5. 先驗 native process／stdio 協定與退出，再另驗登入桌面 session 與選定服務的實際操作。失敗先回報，不換服務、別台或偷偷重裝。

## 名錄不是就緒證明

SSH config／Include 是 SSH alias 的來源，無需再寫一份 host／IP／user registry。相對 Include 以使用者的 `~/.ssh` 為準，依 [OpenSSH Include 契約](https://man.openbsd.org/ssh_config#Include) 展開；無法靜態求值的 token／條件只標示候選，不跑 Match exec。

HTTP、本機 stdio、Herdr 仍沿用各自配置；不強造 SSH alias，也不因 HostName 相同就把不同連線宣稱為同一裝置。離線名錄的 configured／recorded 狀態不代表連得上、登入桌面可用或允許起服務。

CUA 本機與 Windows-MCP 本機共用「明確選這台、服務許可各自檢查」的規則，不共用 transport 設定；任一服務的本機許可不會授權另一個。CUA 的 base opt-in 格式看 public example，不新增裝置 registry 或另一份私人配置。

## CUA

現在先用的是 dotfiles 的 mise 全域任務和官方 `cua-driver`：Windows 本機直接叫官方 `cua-driver serve`（前景）、`status`、`stop`、`call`；從 Linux `mise -C $HOME run cua:remote <host> up|ps|down|call <tool> [json]`。步驟、實測結果、新舊入口對照和退回方式只放 dotfiles 的 [cua-windows.md](https://github.com/henry5720/dotfiles/blob/main/docs/how-to/cua-windows.md)，這裡不重抄。

| 舊入口 | 狀態 | 原因 |
|---|---|---|
| `device-access`／`remote-access` 的 `cua --local` | Deprecated，行為不變、仍可用 | 官方 `cua-driver` 指令已實測可替代；經原生 launcher 起還可能被清掉（[dotfiles #486](https://github.com/henry5720/dotfiles/issues/486)） |
| `remote-access up\|ps\|call\|down cua <host>`、`device-access call cua <host>` | Deprecated，行為不變、仍可用 | `cua:remote <host> up\|ps\|down\|call` 取代（[dotfiles #497](https://github.com/henry5720/dotfiles/issues/497)） |

### CUA 本機（Deprecated）

流程與命令只放在 [skill 的 CUA 分支](../../skills/device-access/SKILL.md#cua)。本機包裝只負責目標、官方固定 exe、非提權 active 登入 session、自有 socket／PID、lock與原子紀錄；實際呼叫及輸出格式交給官方 CLI，沒有Rust、SDK、自製IPC或代理。

| 檢查／動作 | 能確認 | 不能保證 |
|---|---|---|
| process creation／exe／SID／session、PID檔與socket PID預檢 | 已知身分錯配或foreign時拒絕，不按程序名稱掃殺 | 官方CLI重連後仍是同一個pipe handle；預檢後有替換競態 |
| state owner／DACL／reparse唯讀檢查、檔案lock與atomic replace | 拒絕已知可被其他身分寫入、連結或格式錯誤的紀錄，序列化本包裝的操作 | 惡意同使用者、系統管理員或檢查後的檔案競態；不是完整sandbox |
| 官方 `stop --expected-pid` | 停止請求明確帶本紀錄PID；錯配不改成掃殺 | timeout後daemon一定停止；結果未知會保留紀錄，不重試、不盲殺 |
| finite CLI使用Windows Job | timeout／取消可收回本次CLI及其wrapper後代，原bytes正常串流 | daemon的GUI工作已取消；daemon不因call失敗被強殺 |
| 非UI health固定摘要 | 只檢binary_version／platform_supported／session_active並隱藏原輸出 | 使用者授權、視窗、輸入或截圖真的成功 |

紀錄在Windows已知LocalAppData的 `agent-config/cua-local`，不是新的裝置配置。只動本紀錄的socket／PID檔；啟動失敗或unknown狀態可能留下自有紀錄供下次明確查詢／停止，不會清除foreign服務。官方bin若是junction，只解析它的最終exe位置，不修改安裝或權限。

原SSH／Herdr分支與既有health測試保留。CI只用fake CLI及隔離資料，不執行真的Driver serve或桌面操作；真機一般權限session、官方安裝與GUI操作仍須另經授權驗收。

## 驗收界線

CI 的 fake executable／stdio server 不操作桌面；驗 entry、argv、依賴、schema 與退出，不等於真 Windows-MCP 已可操作。CUA locator／版本可讀也不等於 serve／call／背景 GUI 通過；正式 desktop 驗證由 coordinator 另安排，PR 需列固定 SHA 與未驗項。

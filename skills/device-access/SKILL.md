---
name: device-access
description: 裝置操作：選定要操作哪台與哪個服務，列本機／SSH alias 和既有服務連線，用 Windows-MCP 或 CUA 操作裝置。目標未指定、多台不清楚、原生 Windows／WSL 本機選路、需要在兩個服務間選擇時使用。SSH 轉發、Funnel、quick tunnel 的連線生命週期用 remote-access。
---

# device-access

此入口只負責既有服務的選路；Windows-MCP 保留 MCP 工具，CUA 保留 CLI。程式與參數看 `scripts/device-access --help`；共用既有 `remote-access` 的服務配置、state／key，不建立另一份裝置 registry。

## 先選裝置與服務

1. 依使用者指定確認兩件事：哪個裝置、哪個服務。沒有指定或有歧義先問；只剩一台遠端可用也不是「本機」。服務不可用就回報，不自行換服務或裝置。
2. 需要名錄時跑 `device-access devices`：離線讀本機環境、SSH config／Include 與既有連線記錄，不執行 Match exec、不探測或啟服務。`configured-not-probed`／`recorded-not-probed` 不是 ready，也不是啟動授權；條件式 Include 的 alias 只是候選。
3. 本機是執行入口所在裝置；Windows session 是另一件事。在原生 Windows 或有 interop 的 WSL 可有 Windows 本機 stdio；一般 Linux 不會因某台 Windows 在線就成為那台的 local。SSH alias 只用於 SSH，HTTP／stdio 不需強造 alias；跨連線方式的同裝置 mapping 未知就明說。
4. 依工作與服務的工具描述選擇，沒有固定排名／每用途預設：GUI／Windows session 的條件與操作守則讀 `windows-access`；使用者指定 Windows-MCP 就走下面 MCP，指定 CUA 就讀 [CUA 分支](#cua)。

完成條件：裝置與服務明確、選用的連線已配置；未驗的 readiness／session 清楚列出，不以名錄代驗。

## Windows-MCP

統一 MCP server 仍叫 `windows-mcp`，source 由 `device-access mcp windows-mcp` 啟動。每次操作帶且只帶一種路由參數：

| 目標 | 工具參數 |
|---|---|
| 執行入口所在裝置 | `local: true` |
| SSH alias desk | `host: "desk"` |
| 真正名為 local 的 SSH alias | `host: "local"`，仍是 SSH 連線，不是本機縮寫 |

- `host`／`local` 互斥且不傳上游。缺目標或雙填不執行；上游同名欄位衝突就停止，不覆蓋 schema。
- native Windows 要有 `proxy.local_stdio_windows`，WSL 用 `proxy.local_stdio`；配置存在才准該 stdio 按需啟動。格式與遷移看 [services.example.yaml](../remote-access/services.example.yaml)，先 `device-access config check`。exe 缺失不自裝、不提權、不改持久設定。
- 遠端仍用既有服務連線；要 `up/down/ps` 時讀 `remote-access` 的服務管理與客戶機器限制。alias 存在不等於已 up；離線不改選本機或其他 host。
- `list_hosts`／`ps` 是服務狀態查詢，可能連既有 host；要純離線名錄用 `devices`。有客戶機器先遵守 `remote-access` 的查詢授權限制。

完成條件：對明確裝置的該服務驗證成功；stdio initialize／tools/list 只代表協定可用，桌面與實際操作仍依服務驗證。

## CUA

先讀 `windows-access` 的 [cua.md](../windows-access/cua.md)：官方 `cua-driver` 加共用任務 `cua:up`、`cua:remote` 是先用的路。下面的 `device-access ... cua` 是舊入口：`--local` 已 **Deprecated**（改用 `cua:up` 和官方 `cua-driver`），使用者明確指定才用；`call cua <SSH alias>` 也 **Deprecated**（改用 `cua:remote <host> call`）。判定與退回方式看 dotfiles 的[新舊入口對照](https://github.com/henry5720/dotfiles/blob/main/docs/how-to/cua-windows.md#新舊入口對照)。

舊入口用 `device-access call cua <SSH alias> <tool> '<json>'`，沿用既有 SSH／SFTP／Herdr；先明確 up，call 不自行啟服務。它不是 Windows-MCP；不另造 MCP、代理或自製常駐程序，啟動的只有官方 Driver。

以下是 Deprecated 的 `--local` 分支。CUA CLI 用 `cua --local` 取代 SSH host 的位置，不使用 MCP 的 `local:true`。兩個入口共用同一份 `services.yaml`：只有 `services.cua.local_windows: true` 許可本機分支，缺省拒絕，`hosts` override 與其他服務的 proxy 不授權它；欄位與限制看 [public example](../remote-access/services.example.yaml)。真的 SSH alias `local` 仍是遠端，不能與 `--local` 同填。

原生 Windows 本機流程（`remote-access` 同參數）：

1. `device-access config check`；確認明確允許 `cua.local_windows`。必須由該使用者的非提權 active 登入 session 執行，session 0、不同登入者、WSL 都拒絕。
2. `device-access up cua --local`：只從官方固定 LocalAppData/Programs/Cua/cua-driver/bin/cua-driver.exe 執行 `serve`，建立唯一自有 socket/PID 檔與原子紀錄，不自裝或碰既有 foreign Driver。
3. `device-access ps cua --local`：只做固定3項 `health_report`，僅輸出分類；`health: ok` 表示非UI檢查通過，不代表GUI或客戶畫面驗收。`devices` 是離線 `configured-not-probed`，不是 ready。
4. `device-access call cua --local <tool> '<json>' [--screenshot <檔案>]`：官方 CLI argv、shell=False；JSON走stdin，原始stdout/stderr bytes、exit與截圖參數直接交給CLI，不重造formatter或SDK。
5. `device-access down cua --local`：核紀錄的PID/creation/exe/user/session及socket後，只用官方 `stop --expected-pid`；不按名稱掃殺，unknown／timeout／取消不重試。有限CLI wrapper及後代由owned Job回收，daemon不因call取消而盲殺。

紀錄與lock在Windows已知LocalAppData下的 `agent-config/cua-local`；唯讀核owner/DACL、拒state reparse及已知錯配。失敗保留可核對的自有紀錄，先回報，不自行刪foreign檔、改ACL或換其他endpoint。

**只承諾操作前身分檢查，不承諾同 handle。** 官方CLI內部會依socket path重新連線；檢查後仍有替換競態，不能把預檢宣稱為每個RPC的強綁定。完整限制與未驗範圍看[人看的說明](../../docs/skills/device-access.md#cua-本機deprecated)。

## 舊入口

`remote-access` 舊命令保留；其中 MCP 的省略 host 唯一機器預設及 WSL hostname shortcut 僅供 legacy 相容。新 `device-access` 明確選機，不沿用它們；非裝置的 SSH／Funnel／quick tunnel／key 管理仍在 `remote-access`。

Windows launcher、MCP 設定與 consumer 要成套更新；人看的遷移與未驗界線見 [裝置入口說明](../../docs/skills/device-access.md)。

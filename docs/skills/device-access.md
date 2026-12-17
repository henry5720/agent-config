# 裝置入口：從舊 remote-access 切到 device-access

這份只說明入口遷移。agent 的選機／選服務步驟與命令保留在 [device-access skill](../../skills/device-access/SKILL.md)；配置欄位看 [services.example.yaml](../../skills/remote-access/services.example.yaml)，不另抄一份參數。

## 哪些變、哪些不變

| 項目 | 新入口 | 保留的部分 |
|---|---|---|
| MCP server key | 仍叫 windows-mcp，command 改 device-access | 同一筆 gateway、原上游工具與 host 欄位 |
| 每次選機 | host 或 local:true，缺失／雙填不執行 | host 永遠是 SSH alias，真的 alias local 也不改意義 |
| 舊命令 | remote-access 仍可用 | 僅舊入口保留唯一 host 可省略與 WSL hostname shortcut |
| 配置／state／key／task | 沒有搬家 | 沿用既有私人 services.yaml 與連線記錄 |
| SSH／Funnel／quick tunnel | 留在 remote-access | 不把非裝置連線命令整包改名 |
| CUA | 既有 remote CLI 不變；`--local` 讀同一份配置的專用許可 | 沒有變 MCP；native owned transport 尚未完成，配置有效也不代表 ready |

## 更新順序與確認點

1. 先更新支援 native 配置的 consumer，再處理 Windows launcher／服務配置。舊 consumer 會拒絕新欄位；不要先部署新配置讓舊程式讀取。
2. Windows launcher 必須引用 source 的 Python entry 與唯一 requirements 檔，不靠 Unix shebang、WSL Bash 或當前 cwd。具體部署由 dotfiles 的 [Windows-MCP 說明](https://github.com/henry5720/dotfiles/blob/main/docs/how-to/remote-access/windows-mcp.md) 與配對版本負責，不在 client JSON 手改補丁。
3. 依 skill 的 config check 驗格式；再走 Skillshare 的 MCP dry-run／sync 流程，見 [MCP 說明](../mcp/README.md)。這些是**由獲准操作者執行的遷移**，入口不會自動 sync 或覆寫私人配置。
4. 檢查生成的 server key 仍是 windows-mcp、entry 是 device-access；舊 remote-access launcher 仍可解析。原生 Windows 的 source 在部署所選的 APPDATA skillshare root，不能指向 Unix .config/skillshare。
5. 先驗 native process／stdio 協定與退出，再另驗登入桌面 session 與選定服務的實際操作。失敗先回報，不換服務、別台或偷偷重裝。

## 名錄不是就緒證明

SSH config／Include 是 SSH alias 的來源，無需再寫一份 host／IP／user registry。相對 Include 以使用者的 `~/.ssh` 為準，依 [OpenSSH Include 契約](https://man.openbsd.org/ssh_config#Include) 展開；無法靜態求值的 token／條件只標示候選，不跑 Match exec。

HTTP、本機 stdio、Herdr 仍沿用各自配置；不強造 SSH alias，也不因 HostName 相同就把不同連線宣稱為同一裝置。離線名錄的 configured／recorded 狀態不代表連得上、登入桌面可用或允許起服務。

CUA 本機與 Windows-MCP 本機共用「明確選這台、服務許可各自檢查」的規則，不共用 transport 設定；任一服務的本機許可不會授權另一個。CUA 的 base opt-in 格式及現階段未完成界線直接看 public example，不新增裝置 registry 或另一份私人配置。

## 驗收界線

CI 的 fake executable／stdio server 不操作桌面；驗 entry、argv、依賴、schema 與退出，不等於真 Windows-MCP 已可操作。CUA locator／版本可讀也不等於 serve／call／背景 GUI 通過；正式 desktop 驗證由 coordinator 另安排，PR 需列固定 SHA 與未驗項。

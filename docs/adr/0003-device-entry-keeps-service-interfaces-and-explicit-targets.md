# 裝置入口保留服務介面，操作必須明確選機

> **部分被取代**：`device-access`、`remote-access` 已移除（[#210](https://github.com/henry5720/agent-config/issues/210)）。host／`local:true` 互斥、不自動選機的規則留在 `windows-mcp-hosts`。以下是當時的決定，不再更新。

新增 `device-access` 作為裝置操作入口，保留 `remote-access` 的連線管理與舊命令；Windows-MCP 繼續用一筆 MCP gateway，CUA 繼續用 CLI／SSH／SFTP／Herdr，不造通用 backend 操作 API。裝置、服務、連線方式分開；AI 依工作與使用者指定選服務，沒有每台／每用途預設或全域排名，失敗不自動換服務或裝置。

`local` 是執行入口所在裝置，不是 Windows session。MCP 保留 `host` 表示 SSH alias（包括名為 local 的 alias），另以互斥的 `local:true` 表示本機，避免改寫舊 alias 的意義；路由欄位不傳上游，遇同名欄位衝突明確停止。新入口缺目標不執行，舊入口的唯一 host 預設與 WSL hostname shortcut 僅留作相容，不擴大到新入口。

不另建跨 transport 的裝置 registry，也不把 HTTP／stdio 強塞成 SSH alias；同裝置 mapping 不明就報告未知。SSH Include 只作離線候選名錄、不執行 Match exec，實際連線交 OpenSSH。native stdio 的 command／args 由既有服務配置明確允許才按需啟動，不因發現 exe 自動啟服務；不自動安裝、提權或改持久設定，也不另造審批系統。

## 取捨

- 不全域 rename：既有配置／state／key／task 與非裝置 tunnel 功能留在原位，避免入口名稱變更變成大規模遷移。
- 不把 CUA 偽裝成 MCP 或加新 daemon：目前沒有 CUA 原生 local transport，就明列未支援，而不是以另一服務掩蓋缺口。
- 不把 Native launcher 可解析、stdio initialize 或 Driver locator 成功混成桌面／GUI 驗收。

這補充 [ADR 0001](0001-remote-access-is-the-mcp-entry-for-hosts.md) 的統一 gateway，不推翻 [ADR 0002](0002-browser-multi-host-uses-playwright-cli-sessions.md) 的 browser 具名 session 決策。實作與驗收分開追蹤：[原生連線](https://github.com/henry5720/agent-config/issues/191)、[新入口與相容遷移](https://github.com/henry5720/agent-config/issues/192)。

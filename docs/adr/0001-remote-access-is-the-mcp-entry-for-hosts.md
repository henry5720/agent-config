# 多台 Windows 共用一筆 MCP：remote-access 自己當入口，工具帶 host

> **已被取代**：dotfiles 的 [ADR 0009](https://github.com/henry5720/dotfiles/blob/main/docs/adr/0009-official-tools-plus-mise-tasks-no-unified-framework.md) 決定不再用統一框架。多台 Windows-MCP 的入口改由 `windows-mcp-hosts` 提供，`remote-access` 已移除（[#210](https://github.com/henry5720/agent-config/issues/210)）。以下是當時的決定，不再更新。

裝置入口與顯式本機選路後由 [ADR 0003](0003-device-entry-keeps-service-interfaces-and-explicit-targets.md) 補充；這裡的 hostname shortcut 僅保留在 legacy 入口。

要從四個 client（Claude Code、Codex、OpenCode、pi）同時操作多台 Windows：henry-desktop、henry-laptop、量華的 lianghua，以及跳板後面的 vm-1、vm-2。新增一台只能跑 `remote-access up windows-mcp <host>`，不改 `mcp.yaml`、不 sync、不重開 session，而且每次操作都分得清是哪台。

決定：`mcp.yaml` 只留一筆 `windows-mcp: {command: remote-access, args: [mcp, windows-mcp]}`。`remote-access mcp` 是 stdio 的 MCP server：

- 每個上游工具多一個 `host` 參數（ssh config 的 Host）。
- 呼叫時照 `ps` 的查法找那台，轉發到它的 serve 網址或 forward 的本機 port。
- agent 就在那台的 WSL 時，改走本機 stdio。

這推翻 [#141](https://github.com/henry5720/agent-config/issues/141) 第 32 條（每台一筆、以機器命名，#143 實作）。理由：remote-access 已經知道哪台開著（`ps`）、怎麼連（serve／forward）、帶什麼 key（`key`），gateway 缺的只是轉發這一層。放在 CLI 裡有這些好處：

- 機器清單只有一份
- 不開 port、不常駐（client 用時才帶起來）
- 離線的機器只讓打到它的那次呼叫失敗

規格見 [#169](https://github.com/henry5720/agent-config/issues/169)。

## Considered Options

- **每台一筆**（#143 的現況）：每加一台都要改 `mcp.yaml`、`skillshare sync mcp -g`、重開 session。機器一多就跟不上，量華一次就要接好幾台。
- **聚合 gateway，工具名加機器前綴**（業界主流）：新增機器時要靠 `notifications/tools/list_changed` 讓 client 重抓工具清單。查過 7 個現成 gateway：agentgateway、Docker MCP Gateway、1mcp、ContextForge、TBXark/mcp-proxy、sparfenyuk/mcp-proxy、MetaMCP（已 archived）。沒有一個能「照參數選上游」。
- **agentgateway v1.7.0**（實測）：
  - 設定檔會自動 reload，但只對新 session 生效。它不宣告 `listChanged`，已經連上的 session 收不到通知。
  - **任一上游離線時，新 session 的 initialize 回 500，連在線的上游都不能用。** 使用者的 Windows 常關機，所以不可行。
  - 對 client 的 port 一律綁所有網卡。
  - 第一次啟動會把 session key 寫回設定檔。
- **nginx**：只轉 HTTP，看不懂 MCP，不能合併 `tools/list`，等於還是每台一筆。
- **Docker MCP Gateway**：stdio，文件說有處理 `list_changed`。但每台 agent 機器都要裝 Docker 加外掛，也還沒驗證過，測試成本跟自己寫差不多。

## Consequences

- 工具清單是「上游工具 + `host` 參數 + `list_hosts`」。所有機器都關著時用上次的快取（agent 這台的 `~/.local/state/remote-access/`）；連快取都沒有時只有 `list_hosts`，第一次 `up` 後在 session 裡重連一次 MCP。
- 好幾台都走 forward 時，`up` 從 18000–18099 自動挑本機 port（#141 留下的 `local: auto`）。browser 後來也改用它，見 [ADR 0002](0002-browser-multi-host-uses-playwright-cli-sessions.md)。
- `remote-access mcp` 用 Python 官方 `mcp` SDK（版本釘死），經 `uv run --with` 帶依賴，所以 agent 機器要有 uv（dotfiles 勾 agent-config 時會裝）。
- browser 不走這條（原本打算每台起一個 chrome-devtools-mcp 再轉發），改成 playwright-cli 每台一個 session，見 [ADR 0002](0002-browser-multi-host-uses-playwright-cli-sessions.md)。另外，remote-access 本身查過有沒有在造輪子：起 Interactive task、tailscale serve、`ssh -L`／ProxyJump、驗證、`ps`，都沒有現成工具能一次做完。只有 IP allowlist 跟 Tailscale grants 重疊，之後可以評估改用 grants。

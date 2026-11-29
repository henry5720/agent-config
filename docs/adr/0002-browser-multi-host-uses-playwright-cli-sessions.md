# browser 同時接多台：每台一個本機 port、playwright-cli 一台一個 session，不做 MCP gateway

要同時操作好幾台使用者 Windows 上的獨立 profile Chrome（`remote-access` 的 `browser` 服務）。原本照 [ADR 0001](0001-remote-access-is-the-mcp-entry-for-hosts.md) 打算做 `remote-access mcp browser`：每台起一個 chrome-devtools-mcp，再像 windows-mcp 那樣轉發、工具帶 `host`。

決定改成：

- `browser` 的 `local_port` 改 `auto`，`up` 每台從 18000–18099 挑一個本機 port。
- agent 用 `playwright-cli -s=<host> attach --cdp=http://127.0.0.1:<port>`，一台一個具名 session。
- chrome-devtools MCP 照舊寫死 `127.0.0.1:9222`。要用它查某一台時 `up browser <host> --local-port 9222`，同時只有一台。這台自己的 headless Chrome 也留在 9222。

理由：

- playwright-cli（0.1.25）本來就能一台一個 session、接任意 CDP 網址，多台只缺「每台一個本機 port」，#170 已經有了。
- 操作、network（`requests`、`route`）、console、錄影（`tracing-*`、`video-start`）playwright-cli 都有。chrome-devtools MCP 獨有的只有效能洞察、Lighthouse、heap snapshot、CSS 樣式，這些是查單一台問題時用的，一次接一台就夠。
- gateway 要每台（或這台每個 port）多一支常駐的 chrome-devtools-mcp、加轉發和工具清單快取，換到的只有上面那幾個查原因的工具。

規格見 [#171](https://github.com/henry5720/agent-config/issues/171)。

## Consequences

- 9222 不再是「使用者的獨立 profile」的固定入口：`up browser` 印出的 port 才是。直接打 9222 的 skill 接到的是這台的 headless，或剛好轉到 9222 的那一台。
- 插件（`playwright-extension-attach`，relay 9555）維持一次一台。

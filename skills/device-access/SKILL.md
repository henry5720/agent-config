---
name: device-access
description: Deprecated，改用新路徑：操作 Windows 用 windows-sop（多台入口 windows-mcp-hosts，CUA 用 mise 的 cua:remote）、轉別台的 port 用 browser-sop 的 forward、開給 tailnet 外用 share／unshare。只在使用者明確指定舊的 device-access 指令時使用。
---

# device-access（Deprecated）

這支只剩 `up`、`ps`、`down`、`config check`，行為同 `remote-access`，執行時印 Deprecated 和新指令。移除另開 issue。

| 要做的事 | 新路徑 |
|---|---|
| 操作 Windows（Windows-MCP、CUA） | `windows-sop`；多台入口 `windows-mcp-hosts mcp`，CUA 用 `mise -C $HOME run cua:remote` |
| Windows-MCP 的 up／down／ps／key／config | `windows-mcp-hosts <子指令>` |
| 把別台的 port 轉到這台 | `mise -C $HOME run forward <host> <port>` |
| 把這台的 port 開給 tailnet 外 | `mise -C $HOME run share <port>`、`unshare` |

已刪：`devices`、`mcp`、CUA 的 `call` 和 `--local`。舊入口的來龍去脈見 [裝置入口說明](../../docs/skills/device-access.md)。

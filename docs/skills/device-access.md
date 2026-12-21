# device-access、remote-access 的停用

兩支 CLI 進入停用：剩下的子指令執行時印 Deprecated 和新指令，exit code 不變；真正移除（連同 symlink、Windows 原生 launcher）另開 issue。決定的背景見 dotfiles 的 [#514](https://github.com/henry5720/dotfiles/issues/514)。

## 舊指令對照

| 舊指令 | 新指令 |
|---|---|
| `remote-access`／`device-access` 的 `up`、`down`、`ps`、`key`、`config check`（Windows-MCP） | `windows-mcp-hosts` 同名子指令 |
| `remote-access up browser <host>` | `ssh -N -L 127.0.0.1:<本機 port>:127.0.0.1:<port> <host>`，做法見 [browser-sop](../../skills/browser-sop/SKILL.md) |
| `remote-access funnel`、`quick-tunnel` | `tailscale funnel <port>`、`cloudflared tunnel --url http://localhost:<port>` |
| `mcp.yaml` 的 windows-mcp 入口 | `windows-mcp-hosts mcp windows-mcp`（已切換） |
| CUA：`call cua`、`cua --local`、`mode: herdr` 的 `up`／`ps`／`down` | 已刪；Windows 本機用官方 `cua-driver`，從 Linux 用 `mise -C $HOME run cua:remote <host> up\|ps\|down\|call`，見 [cua.md](../../skills/windows-sop/cua.md) |
| `device-access devices` | 已刪；SSH alias 看 `~/.ssh/config` |

## 保留什麼

- `services.yaml` 仍接受 `mode: herdr`，免得共用的配置載入失敗；`up`、`down`、`ps` 對它會報「只支援 tailscale-serve、ssh-forward」。
- `remote-access/scripts/requirements-mcp.txt` 留著，舊 Windows launcher 還引用它，移除 ticket 一併處理。
- 配置、state、key 沒搬家，`windows-mcp-hosts` 沿用。

## 驗收界線

CI 的 fake 工具只驗 entry、參數和輸出，不代表真機通過；Windows 原生 launcher 與 consumer 的更新順序留給移除 ticket。

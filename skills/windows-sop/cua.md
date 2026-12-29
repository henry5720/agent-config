# Cua

Cua Driver 的工具怎麼用（讀 → 動 → 驗、`element_token`、截圖）照官方：裝了 `cua-driver` skill 就照它，沒裝讀[官方 skill（0.73.7）](https://github.com/trycua/cua/blob/cua-driver-rs-v0.73.7/libs/cua-driver/rust/Skills/cua-driver/SKILL.md)和 [cua.ai 文件](https://cua.ai/docs/cua-driver)；那台的版本看 `cua-driver --version`，跟文件版本不同時以那台 `list-tools` 為準。
這份只寫選機、權限、什麼時候用共用任務、從 Linux 經 herdr 的步驟。理由在 dotfiles 的 [cua-windows.md](https://github.com/henry5720/dotfiles/blob/main/docs/how-to/cua-windows.md)，實測結果在[實測紀錄](https://github.com/henry5720/dotfiles/blob/main/docs/research/cua-driver-windows.md)。

## 守則

- **那台由使用者指定**：SSH alias（`desktop`、`laptop`）。沒指定或有歧義先問。
- **照使用者選的裝置、服務、連線方式做**。失敗就停，回報 exit code 和輸出；換裝置、換成 windows-mcp、改走直接 SSH 或 Orca，都先問使用者。
- **Driver 只在那台登入的桌面 session、一般權限跑**：本機 PowerShell、herdr pane、windows-mcp 的 PowerShell 工具。SSH 進去是 Session 0 加提權：`serve` 被官方拒絕，`status`／`call`／`stop` 叫不到桌面上的 Driver（os error 233，[trycua/cua#4957](https://github.com/trycua/cua/issues/4957)）。用系統管理員身分起 Driver 能繞過，擁有人決定不用。
- **只停自己起的**：Linux 起的 Driver 在 herdr 的 `cua` workspace 裡，`down` 只關這個 workspace。看到 `already running, not started by this task`（或 `ps` 說 Driver 在跑但沒有 `cua` workspace）就是別人的 Driver，用它可以，停它要使用者同意。
- **持久設定、安裝、升級交給擁有人**：`autostart enable`、`cua-driver update`、裝 Driver。缺 Driver 時任務 exit 127，回報後問使用者。

## 選路

先找共用任務：`mise -C $HOME tasks ls --global --json`，看 `cua:remote` 的 `description`、`usage`。一律用 `mise -C $HOME run <任務>`（原因見 dotfiles 的 [mise〈坑〉](https://github.com/henry5720/dotfiles/blob/main/docs/tools/mise.md#坑)）。Windows 本機沒有任務，直接用官方 `cua-driver`。清單裡沒有 `cua:remote` 表示這台還沒部署，回報後請使用者部署。

| agent 在哪 | 起 | 查 | 停 | call |
|---|---|---|---|---|
| 那台 Windows 的桌面 session（本機 PowerShell、herdr pane） | 官方 `cua-driver serve`（前景，佔住那個視窗） | 官方 `cua-driver status` | `Ctrl+C` 或關分頁；別的視窗起的用官方 `cua-driver stop --expected-pid <PID>` | 官方 `cua-driver call`，JSON 從 stdin 給 |
| Linux | `mise -C $HOME run cua:remote <host> up` | `... cua:remote <host> ps` | `... cua:remote <host> down` | `... cua:remote <host> call <tool> ['<json>'] [--screenshot <檔>]`，見[下一節](#從-linux-call) |

完成條件：

- 起：`up` 印 `started in herdr workspace cua` 加官方 `status`（herdr 裡看得到 `cua` workspace），或 `already running ...`（別人的，不接管），exit 0；`cua` workspace 已開著且 Driver 在跑就不重開，沒在跑會關掉重開。`serve` 15 秒內沒起來會印 pane 輸出、關掉 `cua` workspace、exit 1；輸出帶 `session 0` 就停：那台的 herdr server 不在桌面 session，照 `herdr-sop` 的 server.md 回報。
- 停：`down` 關 `cua` workspace、確認 `status` 回 `not running`，exit 0。沒有 `cua` workspace 時什麼都不動、exit 1，Driver 若還在就是別人的，回報，不改用別的方式殺。
- `cua:remote` 的 `ps`、`call` 和 `up`／`down` 查 status 的步驟用臨時 herdr workspace，跑完自己關；只有 `up` 開的 `cua` workspace 留著，Driver 隨它的生滅（herdr server 重啟後會還原空的 `cua` workspace，Driver 不會回來，再 `up` 一次）。
- `cua:remote` 印「結果不確定」（查 status 等超過 60 秒，`call` 等超過 120 秒）：先跑 `cua:remote <host> ps` 看實際狀態，再決定要不要重跑 `up`／`down`。

## 從 Linux call

1. `cua:remote <host> up`（印 `already running` 就是別人的，用可以，收不是你的事）。
2. 呼叫工具，工具名和參數照官方 skill：

   ```bash
   mise -C $HOME run cua:remote <host> call list_windows
   mise -C $HOME run cua:remote <host> call get_window_state '{"pid": <pid>, "window_id": <id>, "session": "<task>"}'
   mise -C $HOME run cua:remote <host> call get_desktop_state '{}' --screenshot <Linux 上的 .png>
   ```

   - 輸出是官方 `call` 的原文，exit code 照官方；JSON 省略時當 `{}`，任務自己從 stdin 傳並跳脫單引號。
   - `--screenshot` 把截圖存到 Linux 的那個檔，那台的暫存檔任務會刪。
   - 工具名只收英數字和 `_`，不合就 exit 2、不連線。
3. 不再用時 `cua:remote <host> down`（只限步驟 1 自己起的；沒有 `cua` workspace 就不動）。

完成條件：`call` 印出官方的 JSON 輸出；點擊類的工具回 `unverifiable` 時，重讀 `get_window_state` 確認再決定要不要重點；`call` 印「結果不確定」（等超過 120 秒）時，先 `ps`，再重讀狀態，不直接重跑。

## 上游修好後

[trycua/cua#8122](https://github.com/trycua/cua/pull/8122) 合併前，call 和停都經 herdr。合併、發布、兩台升級並通過 dotfiles 文件〈#8122 合併後改走官方 SSH MCP〉的條件後，才改用官方 SSH MCP；改不改由擁有人決定。起 Driver 仍要桌面 session。

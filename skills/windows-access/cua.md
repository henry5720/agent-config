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

先找共用任務：`mise -C $HOME tasks ls --global --json`，看 `cua:remote` 的 `description`、`usage`。一律用 `mise -C $HOME run <任務>`（原因見 dotfiles 的 [mise〈坑〉](https://github.com/henry5720/dotfiles/blob/main/docs/tools/mise.md#坑)）。Windows 本機沒有任務，直接用官方 `cua-driver`。清單裡沒有 `cua:remote` 表示這台還沒部署，回報後問使用者要部署還是走[舊入口](#舊入口remote-accessdevice-access-cli)。

| agent 在哪 | 起 | 查 | 停 | call |
|---|---|---|---|---|
| 那台 Windows 的桌面 session（本機 PowerShell、herdr pane） | 官方 `cua-driver serve`（前景，佔住那個視窗） | 官方 `cua-driver status` | `Ctrl+C` 或關分頁；別的視窗起的用官方 `cua-driver stop --expected-pid <PID>` | 官方 `cua-driver call`，JSON 從 stdin 給 |
| Linux | `mise -C $HOME run cua:remote <host> up` | `... cua:remote <host> ps` | `... cua:remote <host> down` | `... cua:remote <host> call <tool> ['<json>'] [--screenshot <檔>]`，見[下一節](#從-linux-call) |

完成條件：

- 起：`up` 印 `started in herdr workspace cua` 加官方 `status`（herdr 裡看得到 `cua` workspace），或 `already running ...`（別人的，不接管），exit 0；`cua` workspace 已開著就不重開。`serve` 15 秒內沒起來會印 pane 輸出、關掉 `cua` workspace、exit 1；輸出帶 `session 0` 就停：那台的 herdr server 不在桌面 session，照 `herdr-workflow` 的 server.md 回報。
- 停：`down` 關 `cua` workspace、確認 `status` 回 `not running`，exit 0。沒有 `cua` workspace 時什麼都不動、exit 1，Driver 若還在就是別人的，回報，不改用別的方式殺。
- `cua:remote` 的 `ps`、`call` 和 `up`／`down` 查 status 的步驟用臨時 herdr workspace，跑完自己關；只有 `up` 開的 `cua` workspace 留著，Driver 隨它的生滅（herdr server 重啟時會不會一起結束，沒驗證過）。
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

## 舊入口（remote-access／device-access CLI）

判定結果（[對照與退回方式](https://github.com/henry5720/dotfiles/blob/main/docs/how-to/cua-windows.md#新舊入口對照)）：

- `device-access`／`remote-access` 的 `cua --local`（Windows 本機）：**Deprecated**，改用官方 `cua-driver`。使用者明確指定才用，照 [device-access](../device-access/SKILL.md#cua)。
- `remote-access up|ps|call|down cua <host>`（從 Linux）：**Deprecated**，改用 `cua:remote <host> up|ps|down|call`。使用者明確指定才用；用這組時 `call` 要先用這組的 `up`，收也用這組的 `down`，不跟 `cua:remote` 混著停。

以下是 SSH／Herdr 路徑。

### 安裝

需要安裝時先取得使用者同意，使用 [官方 Cua Driver installer](https://cua.ai/driver/install.ps1)，不是包含其他元件的一般 Cua installer。配合 remote-access 按需起收，指定 `-NoAutoStart -NoConnect -NoTest -NoPathUpdate`：不建立登入自動啟動 task、不改 agent MCP、不跑 installer 的操作測試，也不改 PATH；adapter 使用官方固定路徑。使用 `-RequireSignature` 驗證官方發行檔，失敗就停止，不關閉驗證重試。

### 步驟

1. **起**：`remote-access up cua <host>`，重跑安全。使用者在那台 herdr 看得到 workspace `remote-access-cua`。

   完成條件：印出 `起好了` 或 `已經起好`。readiness 只呼叫 `health_report` 的 `binary_version`、`platform_supported`、`session_active`：代表服務可處理呼叫，不是 Windows 登入 session、GUI 或輸入驗收。失敗只回固定分類，不改呼叫 `list_windows`；它不裝 Cua、不動 herdr server。

   隱式 readiness 的 stdout／stderr 只在 runner 記憶體處理，合計最多 64 KiB、子程序最多 10 秒；超限或逾時會停止這次 owned probe，只留下固定摘要。這不保證 Driver 內部 log 或下方明確 UI 呼叫不落盤；正常 `call` 的原始輸出與截圖行為不變。
2. **操作**：每次都是「讀 → 點 → 再讀」。index 從 `tree_markdown` 每行開頭的 `[數字]` 取，用那行的 `id=` 或名稱比對；視窗同名時靠 `window_id` 分：

   ```bash
   remote-access call cua <host> list_windows | jq -c '.windows[] | [.pid, .window_id, .title]'
   remote-access call cua <host> get_window_state '{"pid": <pid>, "window_id": <id>, "session": "<task>"}' > state.json
   jq -r '.snapshot_id, .tree_markdown' state.json
   remote-access call cua <host> click '{"element_token": "<snapshot_id>:<index>", "session": "<task>"}'
   ```

   完成條件：點完重讀 `get_window_state`，看到預期的改變。`click` 回 `unverifiable` 是正常的，不代表成功或失敗；重讀之前不要重點，會點兩次。逾時也一樣先重讀。
3. **收**：`remote-access down cua <host>`，再刪掉這台的截圖和 `state.json`。

   完成條件：印出 `已收乾淨` 或 `本來就沒開`。別人起的常駐程式它會留著。

### 坑

- 官方 `bin` 與 `packages/current` 使用 junction，elevated SSH 可能查不到預設 executable，即使實際 release binary 已存在。不能只憑 SSH 的 `Test-Path` 判定未安裝；新版 adapter 在一般權限的桌面 pane 檢查，缺檔仍回報 `nocua`。不要改 Windows 權限或改用 elevated daemon 繞過。
- `element_token` 只在同一個 `session`、最近一次 `get_window_state` 有效，每次點之前重讀。
- 截圖：`call cua <host> get_window_state '<json>' --screenshot <這台的檔案>`；整個桌面用 `get_desktop_state`。
- 元件樹沒有名字的東西（例如 RPA-Block 的積木）只能用 `x`、`y` 點，座標照這次截圖的像素。
- 有些程式開起來會自己跳到最前面，例如小算盤。

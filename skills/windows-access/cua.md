# Cua

[Cua Driver](https://github.com/trycua/cua) 沒有接成 MCP，用 `remote-access` CLI 起、呼叫、收。它經那台 herdr 的 pane 跑，因為一般權限的常駐程式會拒絕 ssh 來的呼叫（[trycua/cua#4957](https://github.com/trycua/cua/issues/4957)）。

## 安裝

需要安裝時先取得使用者同意，使用 [官方 Cua Driver installer](https://cua.ai/driver/install.ps1)，不是包含其他元件的一般 Cua installer。配合 remote-access 按需起收，指定 `-NoAutoStart -NoConnect -NoTest -NoPathUpdate`：不建立登入自動啟動 task、不改 agent MCP、不跑 installer 的操作測試，也不改 PATH；adapter 使用官方固定路徑。使用 `-RequireSignature` 驗證官方發行檔，失敗就停止，不關閉驗證重試。

## 步驟

1. **起**：`remote-access up cua <host>`，重跑安全。使用者在那台 herdr 看得到 workspace `remote-access-cua`。

   完成條件：印出 `起好了` 或 `已經起好`。失敗照訊息做；它不裝 Cua、不動 herdr server。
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

## 坑

- 官方 `bin` 與 `packages/current` 使用 junction，elevated SSH 可能查不到預設 executable，即使實際 release binary 已存在。不能只憑 SSH 的 `Test-Path` 判定未安裝；新版 adapter 在一般權限的桌面 pane 檢查，缺檔仍回報 `nocua`。不要改 Windows 權限或改用 elevated daemon 繞過。

- `element_token` 只在同一個 `session`、最近一次 `get_window_state` 有效，每次點之前重讀。
- 截圖：`call cua <host> get_window_state '<json>' --screenshot <這台的檔案>`；整個桌面用 `get_desktop_state`。
- 元件樹沒有名字的東西（例如 RPA-Block 的積木）只能用 `x`、`y` 點，座標照這次截圖的像素。
- 有些程式開起來會自己跳到最前面，例如小算盤。

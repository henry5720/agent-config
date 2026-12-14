# Cua

[Cua Driver](https://github.com/trycua/cua) 沒有接成 MCP，經那台 herdr 的 pane 用 CLI 操作。從 ssh 直接呼叫會被一般權限的常駐程式拒絕（[trycua/cua#4957](https://github.com/trycua/cua/issues/4957)）。

## 步驟

1. 照 SKILL.md〈shell 優先〉第 2 項開 workspace，再開一個 tab 跑常駐程式，讓使用者在 herdr 看得到（行程清單已經有 `cua-driver` 就跳過，收的時候也別停它）：

   ```bash
   ssh -n <host> "herdr tab create --workspace <ws> --label cua-daemon --no-focus"
   ssh -n <host> "herdr pane run <daemon pane> \"%LOCALAPPDATA%\\Programs\\Cua\\cua-driver\\bin\\cua-driver.exe serve\""
   ```

   完成條件：那個 pane 印出 `Cua Driver daemon listening`。
2. 操作寫成 `.ps1`，在另一個 pane 跑。每次都是「讀 → 點 → 再讀」。index 從 `tree_markdown` 每行開頭的 `[數字]` 取，用那行的 `id=` 或名稱比對；視窗同名時靠 `window_id` 分：

   ```powershell
   [Console]::OutputEncoding = [Text.Encoding]::UTF8; $OutputEncoding = New-Object Text.UTF8Encoding $false
   $cua = "$env:LOCALAPPDATA\Programs\Cua\cua-driver\bin\cua-driver.exe"
   function cua($tool, $in) { (($in | ConvertTo-Json -Compress) | & $cua call $tool | Out-String) | ConvertFrom-Json }

   (cua list_windows @{}).windows | Select-Object pid, window_id, title
   $s = cua get_window_state @{pid=<pid>; window_id=<id>; session='<task>'}
   $s.tree_markdown
   cua click @{element_token="$($s.snapshot_id):<index>"; session='<task>'}
   ```

   完成條件：點完重讀 `get_window_state`，看到預期的改變。`click` 回 `unverifiable` 是正常的，不代表成功或失敗；重讀之前不要重點，會點兩次。
3. 收：`ssh -n <host> "herdr pane send-keys <daemon pane> ctrl+c"`，`herdr workspace close`，刪掉那台的腳本和截圖。

   完成條件：自己起的 `cua-driver` 行程沒了，workspace 和檔案都不在。

## 坑

- 參數一律從 stdin 給 JSON（沒有參數就給 `{}`），不給會一直等。
- `element_token` 只在同一個 `session`、最近一次 `get_window_state` 有效，每次點之前重讀。
- 截圖：`... | & $cua call get_window_state --screenshot-out-file <路徑>`；整個桌面用 `get_desktop_state`。
- 元件樹沒有名字的東西（例如 RPA-Block 的積木）只能用 `x`、`y` 點，座標照這次截圖的像素。
- 有些程式開起來會自己跳到最前面，例如小算盤。

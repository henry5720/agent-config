# Cua

[Cua Driver](https://github.com/trycua/cua) 沒有接成 MCP，經那台 herdr 的 pane 用 CLI 操作。從 ssh 直接呼叫會被一般權限的常駐程式拒絕（[trycua/cua#4957](https://github.com/trycua/cua/issues/4957)）。

## 步驟

1. 照 SKILL.md〈shell 優先〉第 2 項開 workspace，再開一個 tab 跑常駐程式，視窗留著讓使用者看得到：

   ```bash
   ssh -n <host> "herdr tab create --workspace <ws> --label cua-daemon --no-focus"
   ssh -n <host> "herdr pane run <daemon pane> \"%LOCALAPPDATA%\\Programs\\Cua\\cua-driver\\bin\\cua-driver.exe serve\""
   ```

   完成條件：那個 pane 印出 `Cua Driver daemon listening`。
2. 操作寫成 `.ps1`，scp 過去，在另一個 pane 用 `powershell -NoProfile -ExecutionPolicy Bypass -File <路徑>` 跑。每次都是「讀 → 點 → 再讀」：

   ```powershell
   [Console]::OutputEncoding = [Text.Encoding]::UTF8          # Cua 輸出 UTF-8，Windows PowerShell 照系統編碼（Big5）讀，中文標題會弄壞 JSON
   $OutputEncoding = New-Object Text.UTF8Encoding $false
   $cua = "$env:LOCALAPPDATA\Programs\Cua\cua-driver\bin\cua-driver.exe"
   function cua($tool, $in) { (($in | ConvertTo-Json -Compress) | & $cua call $tool 2>$null | Out-String) | ConvertFrom-Json }

   (cua list_windows @{}).windows | Select-Object pid, window_id, title
   $s = cua get_window_state @{pid=<pid>; window_id=<id>; session='<任務名>'}
   $s.tree_markdown                                            # 每個元件前面的 [數字] 是 index
   cua click @{element_token="$($s.snapshot_id):<index>"; session='<任務名>'}
   ```

   完成條件：點完重讀 `get_window_state`，看到預期的改變。`click` 回 `unverifiable` 是正常的，不代表成功或失敗；重讀之前不要重點，會點兩次。
3. 收：daemon pane 送 `ctrl+c`，`herdr workspace close`，刪掉那台的腳本和截圖。

## 坑

- 參數一律從 stdin 給 JSON（沒有參數就給 `{}`），不給會一直等。
- `element_token` 只在同一個 `session`、最近一次 `get_window_state` 有效。
- 截圖：`... | & $cua call get_window_state --screenshot-out-file <路徑>`；整個桌面用 `get_desktop_state`。
- 元件樹沒有名字的東西（例如 RPA-Block 的積木）只能用 `x`、`y` 點，座標照這次截圖的像素。
- 有些程式開起來會自己跳到最前面，例如小算盤。

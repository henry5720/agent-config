# 打卡

規則以 `pms` MCP 的工具說明為準；這裡只寫使用者的偏好和 MCP 做不到的定位。

## 步驟

1. **讀狀態**：直接 `get_my_attendance` operation=current，照 `allowedActions` 決定上班卡或下班匯總；再用 operation=punch_mode 看今天是 `onsite` 還是 `remote`。
   打卡用不到 `get_my_context`（回傳整份權限表）。
2. **給使用者確認**：上班卡列出可勾的工作；下班匯總列出每項時數（參考 `clockOutSuggestion` 和當天實際做的事）。
   會議掛在「TeamSync 系統開發 › 會議」（持續進行的任務）。沒有對應工作的時數用專案筆記（`targetType=project_note`）掛到專案。
   用 operation=clock_choices 找工作時帶 `query`。
   `onsite` 而且要從別台抓定位時，同一則一起問「筆電在你旁邊嗎？」：抓到的是筆電的位置。不在旁邊就請使用者用網頁打卡頁。
   **完成條件**：使用者看過這張表後說要打卡（不用逐項確認），該問筆電的也答了。
3. **抓定位**：`remote` 日不用抓，不帶 `gps` 送；回「需要裝置定位」才照 `onsite` 做。`onsite` 日確認完緊接著跑，跑完就送。

   | agent 跑在哪 | 指令 |
   |---|---|
   | WSL | `/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$(wslpath -w <skill 目錄>/scripts/gps.ps1)"` |
   | Windows 桌面 | `powershell -NoProfile -ExecutionPolicy Bypass -File <skill 目錄>\scripts\gps.ps1` |
   | 別台（EC2、Linux、macOS） | ssh 到筆電跑，指令在下面 |

   ```bash
   ssh -o ConnectTimeout=10 laptop "powershell.exe -NoProfile -ExecutionPolicy Bypass -EncodedCommand $(iconv -f UTF-8 -t UTF-16LE <skill 目錄>/scripts/gps.ps1 | base64 | tr -d '\n')"
   ```

   能不能用看這次印出的 `accuracy`：500 以內就送；超過 500、報錯或 ssh 連不上，請使用者改用網頁打卡頁，停。
4. **送出並回讀**：`record_my_attendance`，再用 `get_my_attendance` operation=roster（`date`=今天）讀回。
   **完成條件**：回報打卡時間、地址、精確度和各項時數。

實測紀錄和踩過的雷：[reference.md](reference.md)。

# 打卡：實測紀錄與雷

- **不設精度門檻**（Henry 2026-12-31 決定）：PMS 收什麼就送什麼。伺服器 100 km 內都收，只在畫面標「粗略位置」；桌機沒連 Wi‑Fi 時實測 50554 公尺，也在範圍內。
- **ssh 跑 `gps.ps1` 拿得到 Wi‑Fi 定位。** 2026-12-14 從 EC2 ssh 過去，兩台都在 session 0：henry-laptop（Wi‑Fi 已連線）
  `accuracy` 59–60，跟從桌面 session 跑的 59 一樣；henry-desktop（Wi‑Fi 未連線）50554。2026-11-27 desktop 的 50000 當時歸因給
  ssh 沒有桌面，是錯的。比較可能是 Wi‑Fi 沒連線，但沒有把 desktop 連上 Wi‑Fi 再測。
  2026-12-31 從 EC2 ssh 到 henry-laptop：`accuracy` 70，整個指令 3.7 秒。
- **筆電本機的精確度**：2026-11-19、11-26、11-27 在辦公室（台北松山）66–73 m，
  地址解析成「台北市松山區敦化北路2號附近」，跟網頁打卡的紀錄一致。
- **伺服器的定位時效**：`capturedAt` 早於現在 2 分鐘以上，或晚於現在 30 秒以上，回「裝置定位已過期，請重新定位後打卡。」
  （`senyu-pms` `beea1b7f9` 的 `lib/attendance-roster.ts:226-229`；`clock_in`、`clock_out`、`makeup_punch`、`amend_own_day` 補下班卡時都會檢查）。
  `location.md` 因此不寫時效規則：2026-12-31 用假 PMS 伺服器乾跑，模擬定位過期 6 次，agent 都自己重抓一次再送。
- **Windows 會回快取的定位**：2026-12-31 在 henry-laptop 連抓 6 次，`capturedAt` 約每 13 秒才更新一次；
  緊接著重抓可能拿到同一筆，但仍在伺服器的 2 分鐘內。
- **`gps.ps1` 只能有 ASCII 字元。** Windows PowerShell 5.1 把沒有 BOM 的 UTF-8 當系統編碼讀，
  2026-11-26 加了中文註解就整支解析失敗（`MissingEndParenthesisInMethodCall`）。
- **WSL 寫 `powershell.exe` 全路徑**：有些 shell 的 PATH 沒有 Windows 目錄，直接打 `powershell.exe` 會 command not found。
- **未指派事項與 `project_note`**：2026-12-15 網頁新增五筆未指派事項，下班送出後五筆名稱、專案與工時均讀回吻合。本機 `senyu-pms` 的 `app/ui/attendance-work-picker.tsx` 對應 `project_note`，`db/postgres/time-tracking-domain.ts` 把它存到工時紀錄，不建立正式任務。當次只驗了網頁寫入與讀回，未取得 request body，也未完成同日 MCP 寫入對照；本機碼不能單獨證明正式站部署版本。
- **`project_note` 的 `targetId`**：2026-12-14 MCP 用新的 UUIDv4，連同 `projectId`、`title`（當時上限 80 字）實測成功。往後照當次 schema；同一次重試保留原識別與提交內容，避免重複。
- **總結與每筆說明分開**：本人名下有任何未完成的指派工作時，送出不帶 `dayNote`，總結只留在對話；各筆成果寫 `workNote`。
  - 實測：2026-12-30、12-31 MCP `clock_out` 帶 `dayNote` 都被拒，訊息「有被指派的 Issue、任務或子任務時，請回報項目；summary 僅限沒有指派工作的人員。」
  - 規則在本機 `senyu-pms`（`beea1b7f9`）的 `db/postgres/time-tracking-domain.ts:1522-1527`：全公司範圍內，本人還有狀態不是 `done` 的任務／子任務，或不是 `resolved` 的問題，非空白的 `dayNote` 就回 422，跟當天報了哪些項目無關。
  - `clock_out`（同檔 :202）和 `amend_own_day`（:406）呼叫同一個檢查，事後修改沒有例外；`amend_own_day` 省略 `dayNote` 會保留原值（:480）。`amend_own_day` 被拒只看過原始碼，沒有在正式站實測。
- **macOS、Linux 還沒有腳本。** macOS 有 Homebrew cask `corelocationcli` 可讀 CoreLocation，未實測；
  Linux 的 GeoClue 原本靠已關閉的 Mozilla Location Service，不建議。

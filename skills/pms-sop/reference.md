# 打卡：實測紀錄與雷

- **`accuracy` 500 的門檻是自己加的。** 伺服器收到 100 km 都接受，只在畫面標「粗略位置」；
  但超過 500 的多半是 Windows 退回 IP 推估，PMS 不允許拿 IP 座標打卡。
- **ssh 跑 `gps.ps1` 拿得到 Wi‑Fi 定位。** 2026-12-14 從 EC2 ssh 過去，兩台都在 session 0：henry-laptop（Wi‑Fi 已連線）
  `accuracy` 59–60，跟從桌面 session 跑的 59 一樣；henry-desktop（Wi‑Fi 未連線）50554。2026-11-27 desktop 的 50000 當時歸因給
  ssh 沒有桌面，是錯的。比較可能是 Wi‑Fi 沒連線，但沒有把 desktop 連上 Wi‑Fi 再測。
- **筆電本機的精確度**：2026-11-19、11-26、11-27 在辦公室（台北松山）66–73 m，
  地址解析成「台北市松山區敦化北路2號附近」，跟網頁打卡的紀錄一致。
- **定位抓完要立刻送**：伺服器只收 `capturedAt` 在 30 秒內的未來時間到 2 分鐘前的定位，超出回「裝置定位已過期」。
- **`gps.ps1` 只能有 ASCII 字元。** Windows PowerShell 5.1 把沒有 BOM 的 UTF-8 當系統編碼讀，
  2026-11-26 加了中文註解就整支解析失敗（`MissingEndParenthesisInMethodCall`）。
- **WSL 寫 `powershell.exe` 全路徑**：有些 shell 的 PATH 沒有 Windows 目錄，直接打 `powershell.exe` 會 command not found。
- **未指派事項與 `project_note`**：2026-12-15 網頁新增五筆未指派事項，下班送出後五筆名稱、專案與工時均讀回吻合。本機 `senyu-pms` 的 `app/ui/attendance-work-picker.tsx` 對應 `project_note`，`db/postgres/time-tracking-domain.ts` 把它存到工時紀錄，不建立正式任務。當次只驗了網頁寫入與讀回，未取得 request body，也未完成同日 MCP 寫入對照；本機碼不能單獨證明正式站部署版本。
- **`project_note` 的 `targetId`**：2026-12-14 MCP 用新的 UUIDv4，連同 `projectId`、`title`（當時上限 80 字）實測成功。往後照當次 schema；同一次重試保留原識別與提交內容，避免重複。
- **總結與每筆說明分開**：2026-12-14、15 的正式站打卡明細都有工時內容，但「當日總結」為未填寫。本機 `app/ui/attendance/attendance-page.tsx` 在有未完成指派工作時隱藏 `dayNote` 且不送該欄；MCP schema 另有 `dayNote`。正式環境在相同條件下的 MCP 行為與產品意圖尚未驗證，不能只看 schema 就承諾可填。需要驗證時先查現況，不為測試重複打卡。
- **macOS、Linux 還沒有腳本。** macOS 有 Homebrew cask `corelocationcli` 可讀 CoreLocation，未實測；
  Linux 的 GeoClue 原本靠已關閉的 Mozilla Location Service，不建議。

---
name: pms-sop
description: PMS 的個人用法：唯讀查當日工作與相關討論；開、更新 PM 追蹤單或把問題轉工作；上班卡、下班匯總與補打卡；清查逾期任務能否結案；傳私訊、附檔。
---

# PMS 的個人用法

`pms` MCP 提供功能，規則看它的工具說明；這份只寫使用者的流程和實際踩過的雷。

- 開、更新**追蹤單**，或把問題轉成工作：讀 [tracking.md](tracking.md)。
- **打卡**（上班卡、下班匯總、補打卡、每日總結）：讀 [punch.md](punch.md)。
- **逾期任務結案**：讀 [completion.md](completion.md)，按原完成條件與驗收證據決定能否關閉。
- **傳私訊、附檔**：讀 [messages.md](messages.md)。
- **唯讀查當日工作／討論**：讀 [工作蒐集](../daily-worklog/activity.md)；agent 按該流程直接呼叫 PMS MCP，不必觸發另一支 skill。蒐集本身不改已讀、工時或工作狀態。

## 連線

- 用 `pms` MCP；先確認本次 session 真的列得到工具、讀其 description／input schema，再做唯讀查詢。工具名與 operation 是導航，參數、限制與權限以當次工具及服務回應為準；這份只定義個人使用方式，不複製 API 契約。
- MCP 可用不代表瀏覽器已登入，反之亦然。缺工具與登入過期分開處理，不為缺工具索取帳密或自動改走瀏覽器。
- 這個 session 載不到 PMS 工具時，先回報缺口。只有使用者明確同意另啟 Claude 執行時，才用既有的 headless 備援：

  ```bash
  claude -p --allowedTools 'mcp__pms' < prompt.txt
  ```

  - prompt 從 stdin 傳。`--allowedTools` 會把後面的參數全部吃掉，所以 prompt 不能直接接在後面。
  - 先跑唯讀查詢，確認工具、專案、權限和現有的單。工具列得到不等於寫入已驗證成功。
  - 寫入只使用已確認的內容；schema 支援 `clientMutationId` 時用固定 UUIDv4，要求讀回驗證並回報 id／version。參數變更先重新確認；結果不明先查紀錄，不另產生 ID 重送。
- 瀏覽器只在使用者要求看畫面、需要裝置定位，或 MCP 缺功能／行為不一致需要查證時使用；照當前環境的 browser skill 操作，不把 UI 標籤或 HTTP 成功碼當作資料語義的證明。

## 找目標

打卡照 [punch.md](punch.md) 找。其他寫入前用名稱查出真實的 id 和目前 version：專案用 `get_my_context` 和專案名稱，工作用 `query_project`
（operation=work，帶 `projectId` 和 `query`）。名稱對不上時列出候選給使用者選，id 一律從查詢結果抄。

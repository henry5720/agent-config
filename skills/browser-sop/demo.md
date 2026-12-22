# 給人看的瀏覽器示範

教人怎麼用一個畫面或 API、當驗收證據給人看時，用 `playwright-cli` 錄影加截圖：`attach --cdp` 接上那支 Chrome，`run-code` 跑整段腳本，`page.screencast` 錄影並疊章節字幕和紅框。錄影比零散截圖清楚，因為重點是「畫面操作 → 打哪支 API → 畫面怎麼變」。

- 全程在同一個分頁錄（screencast 綁單一 page），要切 Swagger 就在同分頁 `goto`。
- `page.screenshot` 拍不到 screencast 的疊字和紅框；要有標註的圖就從影片抽格。
- 需要 token 時在腳本裡從 localStorage 讀、直接塞給 Swagger（`ui.preauthorizeApiKey`），不印出來。
- 錄完照 `compress-video` 壓成 mp4。

## DevTools 要入鏡

用 CDP 錄，不在對方 Windows 跑 ffmpeg 錄螢幕（工作排程會跳主控台視窗擋畫面，通知和工作列也會入鏡；使用者否決過）。

- DevTools 前端本身是一個 target（`devtools://devtools/bundled/devtools_app.html`）。網頁和 DevTools 各自 `Page.startScreencast`，在 agent 這台照時間戳合成（DevTools 截圖是整窗寬，網頁疊左上）。
- 疊字要塞進網頁 DOM；`page.screencast` 的疊字錄不到 DevTools 那一路。
- 用 CDP `Runtime.evaluate` 控制 DevTools：`import('./ui/legacy/legacy.js')` 的 DockController 換停靠位置、ActionRegistry `network.clear` 清紀錄；`Common.Revealer.reveal(UIRequestLocation.tab(req,'payload'))` 點開某筆請求。點開請求後篩選會被重設成 All。
- 只開 Payload、Response 這類分頁；Headers 分頁會露出 Authorization token，一律不開。

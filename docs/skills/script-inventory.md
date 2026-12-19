# 哪些 skill 腳本值得遷移？

先驗 CUA。保留現行入口及 [ADR 0003](../adr/0003-device-entry-keeps-service-interfaces-and-explicit-targets.md) 的明確選機規則；
不再為每種工具新增通用 CLI。下表是靜態盤點，不是已棄用清單，也不表示替代方案已可用。

## 自行維護的部分

| Skill | 候選檔案數 | 下一步 |
|---|---:|---|
| [device-access](../../skills/device-access/SKILL.md) | 1 | 先保留選機入口。驗證人不用安裝 Skillshare 也能完成 CUA 操作後，再改使用指引。 |
| [remote-access](../../skills/remote-access/SKILL.md) | 18 | 先比對官方 CUA 路徑。SSH 轉發、Funnel、臨時 tunnel 分開驗證，不能因 CUA 成功就移除共用配置、金鑰處理或 MCP gateway。 |
| [windows-access](../../skills/windows-access/SKILL.md) | 3 | 保留 Windows-MCP 的共用、HTTP、stdio 腳本。先查有哪些 client 需要它們，再驗證原生啟動、連線和結束。 |
| [browser-access](../../skills/browser-access/SKILL.md) | 1 | 比對官方 Playwright Extension 連線方式。若不裝 Skillshare 的共用任務也需要這段 relay 處理，再考慮移到 dotfiles。 |
| [pms-workflow](../../skills/pms-workflow/SKILL.md) | 1 | 位置資料轉換只服務這套 SOP，留在 skill。盤點不呼叫定位服務。 |
| [verify-in-browser](../../skills/verify-in-browser/SKILL.md) | 1 | 驗證結果格式、產生審查報告與該 skill 的證據格式綁定，保留。 |

## 如何判斷 CUA 能否替換

1. 不經舊入口，先驗官方 CLI，再判斷哪些步驟值得做成共用任務。登入自啟會改持久設定，不能因測試就啟用。
2. Windows 本機與 Linux 經 SSH 到 Windows 分開驗。確認登入桌面、啟動命令返回後仍可獨立查詢、能安全停止本次服務，不接管既有程序。非 UI 驗收不代表已操作桌面。
3. 查完舊 CLI、MCP、文件與安裝器的呼叫端，提供替代步驟和回復方式後才標示棄用。確認沒有依賴後再移除。

## 盤點範圍

基準：[agent-config 749e942](https://github.com/henry5720/agent-config/commit/749e9425eb99f739a2d5ea33e102cf46811170e6)。
從 Git 追蹤的 skills 目錄選出 scripts 子目錄內的檔案，以及目錄外常見腳本副檔名，依 skills/.metadata.json 的 entries 區分上游與自有內容。
共 210 個候選檔案，其中 25 個在上表（含依賴清單，不全是執行檔）。其餘 185 個來自 diagnosing-bugs、humanizer-zh、last30days、skillshare、wizard，
改走上游更新，不逐檔搬移。這不是上游安全稽核，不含 hooks 或私人配置。

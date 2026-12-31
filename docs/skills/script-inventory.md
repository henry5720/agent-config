# 哪些 skill 腳本值得遷移？

`device-access`、`remote-access` 已移除（[#210](https://github.com/henry5720/agent-config/issues/210)），不在下表。保留現行入口及 [ADR 0003](../adr/0003-device-entry-keeps-service-interfaces-and-explicit-targets.md) 的明確選機規則；
不再為每種工具新增通用 CLI。下表是盤點與建議，不是已棄用清單，也不表示替代方案已可用。
判準照 [ADR 0004](../adr/0004-skill-scripts-placed-by-maintainer.md) 與 dotfiles 的 [ADR 0008](https://github.com/henry5720/dotfiles/blob/main/docs/adr/0008-reuse-official-tools.md)：
含程式碼不是遷移理由；官方工具已經做得到同一件事，或腳本已經沒有呼叫端，才建議替代或淘汰。

建議分四種：

| 建議 | 意思 |
|---|---|
| 保留 | 官方工具缺這一步，或腳本處理秘密、收尾、順序；照現況維護 |
| 替代 | 官方指令可以取代，驗證後改文件、標棄用 |
| 遷移 | 功能留著，換位置或換做法（例如改成 dotfiles 的全域 mise Task） |
| 淘汰 | 已有新入口取代，確認沒有呼叫端後標棄用、另開 ticket 移除 |

## 誰維護

依 `skills/.metadata.json` 的 entries 區分：有記錄的是上游，`skillshare update` 會覆蓋，不逐檔遷移。

- **上游**：diagnosing-bugs、humanizer-zh、skillshare 帶的 31 個檔案（last30days、wizard 已移除），跟著上游更新。
- **自製、有腳本**：下表四支 skill（含依賴清單、schema、範例設定，不全是執行檔）。
- **自製、沒有腳本**：compress-video、daily-worklog、herdr-sop、issue-status、matt-sop、md-to-pdf-sop、
  pr-review-and-verify、worktree-sop、writing-for-humans。只有文字、樣式檔（`pdf.css`）或 `agents/openai.yaml`，不在這次盤點範圍。

## 每項建議

| 工具（功能） | 建議 | 官方或成熟替代 | 理由 |
|---|---|---|---|
| `windows-mcp-hosts`（`up`／`down`／`ps`／`key`／`mcp`／`config`） | 保留 | 只有零件：`windows-mcp serve`、`tailscale serve`、`ssh -L` | 一個 MCP 入口接本機加好幾台，官方沒有；另外經 sftp 送 key、在登入桌面 session 建 task、起完驗證、記錄連線，都是漏秘密或順序錯就壞的步驟 |
| `windows-mcp-stdio`、`windows-mcp-common.sh` | 保留 | 官方 `windows-mcp serve --transport stdio`（腳本就是叫它） | 從 WSL 叫的 PowerShell 沒有 mise shims 的 PATH，要靠腳本找 exe 的完整路徑 |
| `windows-mcp-http.ps1` | 保留，查使用狀況 | `windows-mcp serve` 的 HTTP transport | 只給 ssh 不到那台時手動起 server；包了換 key、不印 key、防火牆檢查。呼叫端只剩文件 |
| `playwright-extension-attach` | 保留 | `playwright-cli attach --extension=chrome` 只接同一台的 Chrome | 腳本把 relay 轉到使用者那台（ssh 或 cloudflared）、不讓帶 token 的網址落地或印出、逾時收乾淨；官方沒有遠端 relay |
| `gps.ps1` | 保留 | 沒有：PMS MCP 要呼叫端自己給 gps JSON | 只服務打卡 SOP，用 .NET 的 Windows 定位 API |
| `render-report.py`、`result.schema.json` | 保留 | 沒有 | 驗的是自己定的逐條判定契約，報告格式與證據附件規則綁在 verify-in-browser |

## 相依關係

dotfiles 路徑以〈盤點範圍〉的基準 commit 為準，`docs/` 底下只列直接寫到指令的文件。

### windows-sop 的腳本

| 種類 | 相依 |
|---|---|
| 外部工具 | Python ≥ 3.11、`ssh`／`sftp`、`tailscale`、WSL 的 `powershell.exe`、Windows 的 `windows-mcp`（dotfiles `tool-table.yaml` 用 mise 的 `pipx:windows-mcp` 裝） |
| 安裝器（dotfiles） | `home/dot_local/bin/symlink_windows-mcp-hosts.tmpl`；Windows 由 `home/.chezmoiscripts/run_after_zy-device-entry.ps1.tmpl` 生成原生 `windows-mcp-hosts.exe`，CI 在 `.github/workflows/windows-device-entry.yml` |
| 私人配置（dotfiles） | `home/dot_config/private_remote-access/private_services.yaml.tmpl`（解密後部署到 `~/.config/remote-access/services.yaml`） |
| 執行期狀態 | `~/.config/windows-mcp/auth.env`（key）、`~/.local/state/remote-access/connected`（up 過的機器） |
| MCP client | `mcp.yaml` 的 `windows-mcp` → `windows-mcp-hosts mcp windows-mcp`，同步到 claude、codex、opencode、pi |
| 呼叫端 | `windows-mcp-stdio` ← `services.yaml` 的 `proxy.local_stdio` ← `hosts_mcp.py`；`windows-mcp-http.ps1` 只有 [reference.md](../../skills/windows-sop/reference.md) 的手動流程 |
| 文件 | dotfiles `docs/how-to/windows-skills.md`、`docs/how-to/remote-access/`（windows-mcp、native-entry、configuration） |
| 測試 | `tests/test_windows_sop.py`、`test_windows_mcp_*.py`、`test_windows_native_mcp.py` |

### playwright-extension-attach

| 種類 | 相依 |
|---|---|
| 外部工具 | `playwright-cli` ≥ 0.1.23、`python3`、`--tunnel` 要 `cloudflared` |
| 安裝器（dotfiles） | `home/dot_local/bin/symlink_playwright-extension-attach.tmpl`，勾了 playwright-cli 和 agent-config 才部署 |
| 文件 | dotfiles `docs/how-to/remote-access/browser.md`、`docs/how-to/remote-access/README.md`、`docs/new-machine-setup.md`、`docs/tools.md`、`docs/how-to/windows-skills.md`、`AGENTS.md` |
| 測試 | `tests/test_playwright_extension_attach.py`；dotfiles `script/tests/e2e.sh` 檢查 symlink |
| 相關 MCP | `chrome-devtools` 寫死 9222；9555 的 relay、9222 的 CDP 由 dotfiles 的[本機 port 總表](https://github.com/henry5720/dotfiles/blob/main/docs/how-to/remote-access/README.md#本機-port-總表)分配 |

### gps.ps1、render-report.py

| 腳本 | 呼叫端 | 外部工具 | 測試 |
|---|---|---|---|
| `gps.ps1` | pms-sop 的 [location.md](../../skills/pms-sop/location.md)（本機、WSL、ssh 三種跑法） | Windows PowerShell 5.1、Windows 定位權限 | 沒有 |
| `render-report.py` | verify-in-browser、pr-review-and-verify 的收尾 comment；dotfiles `docs/how-to/windows-skills.md` | `uv`（勾 agent-config 時由 mise 裝）、`jsonschema` | `tests/test_browser_verification.py` |

## 後續遷移清單

每項可以單獨開 ticket、單獨做。都照 [ADR 0008](https://github.com/henry5720/dotfiles/blob/main/docs/adr/0008-reuse-official-tools.md)：
新路徑驗過、呼叫端改完、寫好回復方式，才標棄用；移除另開 ticket。

1. **查 `windows-mcp-http.ps1` 還有沒有人用。**
   它只服務 ssh 不到那台時的手動流程。近期沒有使用紀錄，就比對 Windows-MCP 官方 HTTP transport 的驗證方式，決定保留或標棄用。
2. **升 `playwright-cli` 時重查官方是否支援遠端 relay。**
   支援了就用官方方式取代 `playwright-extension-attach` 的轉發部分，token 不落地的要求不變；dotfiles 的 symlink 與 e2e 檢查一起改。

`gps.ps1`、`render-report.py`、`windows-mcp-hosts mcp` gateway 不列：上表的理由在官方工具補上那一步之前都成立。

## 盤點範圍

基準：agent-config [2d10309](https://github.com/henry5720/agent-config/commit/2d10309c54f0846433ac8a8e0e33eaa612845974)、
dotfiles [ceddeb0](https://github.com/henry5720/dotfiles/commit/ceddeb090781ec302ea197d8450fc364ae4535e8)（兩邊都是 spec 488 的整合分支，合併前可能還沒推上 GitHub）。
從 Git 追蹤的 skills 目錄選出 scripts 子目錄內的檔案，以及目錄外常見腳本副檔名，共 210 個候選檔案（自製 25、上游 185）；其中 `device-access`、`remote-access` 的檔案之後已移除。
相依關係用 `git grep` 找兩個 repo 裡的腳本名稱，加上 `mcp.yaml`、dotfiles 的 `.chezmoiignore`、`tool-table.yaml`、mise 設定。
沒查的：各台機器上 client 實際的 MCP 設定、這兩個 repo 以外的呼叫端、上游腳本的安全稽核、hooks。

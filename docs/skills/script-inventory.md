# 哪些 skill 腳本值得遷移？

先驗 CUA。保留現行入口及 [ADR 0003](../adr/0003-device-entry-keeps-service-interfaces-and-explicit-targets.md) 的明確選機規則；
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
- **自製、有腳本**：下表六支 skill，共 25 個檔案（含依賴清單、schema、範例設定，不全是執行檔）。
- **自製、沒有腳本**：compress-video、daily-worklog、herdr-sop、issue-status、matt-sop、md-to-pdf-sop、
  pr-review-and-verify、worktree-sop、writing-for-humans。只有文字、樣式檔（`pdf.css`）或 `agents/openai.yaml`，不在這次盤點範圍。

## 每項建議

CUA 相關的列在同一張表，已由 [dotfiles #491](https://github.com/henry5720/dotfiles/issues/491) 到
[dotfiles #494](https://github.com/henry5720/dotfiles/issues/494)、[agent-config #199](https://github.com/henry5720/agent-config/issues/199)
依實測結果判定；新舊入口對照與退回方式見 dotfiles 的[新舊入口對照](https://github.com/henry5720/dotfiles/blob/main/docs/how-to/cua-windows.md#新舊入口對照)。

| 工具（功能） | 建議 | 官方或成熟替代 | 理由 |
|---|---|---|---|
| `device-access devices` | 保留 | 沒有：`ssh -G` 只解單一 alias，不含服務連線記錄 | 離線名錄，不探測、不起服務，選機規則靠它 |
| `device-access mcp windows-mcp` | 保留 | 沒有：Windows-MCP 一個 server 只管一台 | `mcp.yaml` 的 `windows-mcp` 指向它，四個 client 共用一筆，每次帶 `host` 或 `local:true` |
| `device-access`／`remote-access config check` | 保留 | 沒有 | 驗的是自己的 `services.yaml` 格式 |
| `device-access` 的 CUA 分支：`up/ps/down/call cua --local` | Deprecated（移除另開 ticket） | 官方 `cua-driver serve/status/stop/call` | desktop 實測可替代；經原生 launcher 起可能被清掉（dotfiles #486） |
| `device-access call cua <host>` | Deprecated（移除另開 ticket） | `cua:remote <host> call <tool> [json]` | 有一行任務可替代（dotfiles #497） |
| `remote-access up/ps/down windows-mcp` | 保留 | 只有零件：`windows-mcp serve`、`tailscale serve`、`ssh -L` | 腳本負責經 sftp 送 key、在登入桌面 session 建 task、起完驗證、記錄連線，都是漏秘密或順序錯就壞的步驟 |
| `remote-access up/ps/down browser` | 已遷移（#517） | browser-sop 改用 dotfiles 的 mise 任務 `forward`（`ssh -N -L`，只綁 127.0.0.1）加 `ssh <host> schtasks /run /tn chrome-agent` 和 `playwright-cli attach --cdp` | 自動挑 port、記錄多台、比對是不是那台的 Chrome 不再自動：agent 自己挑 18000–18099 的 port、用 `curl /json/version` 比對。舊指令照停用 ticket 處理 |
| `remote-access key init/rotate` | 保留 | 沒有 | 產生、送出、換掉 key，key 不經過對話 |
| `remote-access mcp`（舊 gateway 入口） | 淘汰（候選） | `device-access mcp` | `mcp.yaml` 已改用新入口；舊入口保留省略 host、WSL hostname 的相容行為。gateway 程式（`remote_access_mcp.py`）新入口也用，只淘汰入口 |
| `remote-access funnel` | 保留 | `tailscale funnel` | 官方指令開得起來，但前景 Funnel 不列在 `tailscale funnel status`、WSL 停不掉 Windows 的 `tailscale.exe`，從公網驗開、驗收要腳本（[reference.md](../../skills/remote-access/reference.md)） |
| `remote-access quick-tunnel` | 保留 | `cloudflared tunnel --url` | 同上：收掉後 Windows 的 `cloudflared.exe` 可能還在、公網照樣通，收尾要從公網確認 |
| `remote-access` 的 CUA：`--local` | Deprecated（移除另開 ticket） | 同上 | 同上 |
| `remote-access up/ps/call/down cua <host>`（`mode: herdr`） | Deprecated（移除另開 ticket） | `cua:remote <host> up/ps/down/call` | 一行任務可替代，不用先跑舊 `up`（dotfiles #497） |
| `windows-mcp-stdio`、`windows-mcp-common.sh` | 保留 | 官方 `windows-mcp serve --transport stdio`（腳本就是叫它） | 從 WSL 叫的 PowerShell 沒有 mise shims 的 PATH，要靠腳本找 exe 的完整路徑 |
| `windows-mcp-http.ps1` | 保留，查使用狀況 | `windows-mcp serve` 的 HTTP transport | 只給 ssh 不到那台時手動起 server；包了換 key、不印 key、防火牆檢查。呼叫端只剩文件 |
| `playwright-extension-attach` | 保留 | `playwright-cli attach --extension=chrome` 只接同一台的 Chrome | 腳本把 relay 轉到使用者那台（ssh 或 cloudflared）、不讓帶 token 的網址落地或印出、逾時收乾淨；官方沒有遠端 relay |
| `gps.ps1` | 保留 | 沒有：PMS MCP 要呼叫端自己給 gps JSON | 只服務打卡 SOP，用 .NET 的 Windows 定位 API |
| `render-report.py`、`result.schema.json` | 保留 | 沒有 | 驗的是自己定的逐條判定契約，報告格式與證據附件規則綁在 verify-in-browser |

## 相依關係

dotfiles 路徑以〈盤點範圍〉的基準 commit 為準，`docs/` 底下只列直接寫到指令的文件。

### device-access、remote-access

| 種類 | 相依 |
|---|---|
| 外部工具 | Python ≥ 3.11、`ssh`／`sftp`、`tailscale`、`cloudflared`、`herdr`（CUA 的 herdr 模式）、Windows 那台的 `windows-mcp`、`cua-driver` |
| 安裝器（dotfiles） | `home/dot_local/bin/symlink_device-access.tmpl`、`symlink_remote-access.tmpl` 連到 skill 的 entry（沒勾 agent-config 由 `home/.chezmoiignore` 排除）；Windows 由 `home/.chezmoiscripts/run_after_zy-device-entry.ps1.tmpl` 叫 `home/.chezmoitemplates/windows-device-installer.ps1` 與 `windows-device-launcher.cs` 生成原生 exe；CI 在 `.github/workflows/windows-device-entry.yml` |
| 私人配置（dotfiles） | `home/dot_config/private_remote-access/private_services.yaml.tmpl`（解密 `.remote-access-services.age`，部署到 `~/.config/remote-access/services.yaml`） |
| 執行期狀態 | `~/.config/windows-mcp/auth.env`（key）、`~/.local/state/remote-access/connected`（up 過的機器） |
| MCP client | `mcp.yaml` 的 `windows-mcp` → `windows-mcp-hosts mcp windows-mcp`，同步到 claude、codex、opencode、pi |
| 其他工具 | dotfiles 的 `ttyd-serve` 印出 `remote-access funnel open` 讓人照打 |
| skill 與文件 | browser-sop、windows-sop 叫 `remote-access up/down`；`services.example.yaml`；[docs/skills/device-access.md](device-access.md)；dotfiles `docs/how-to/remote-access/`（README、configuration、native-entry、ttyd-serve、windows-mcp、browser）、`docs/configured-host.md` |
| 測試 | 這個 repo 的 `tests/test_device_*.py`、`test_windows_native_mcp.py`、`test_remote_access*.py`、`test_cua_*.py`；dotfiles `script/tests/` 的 native launcher、device entry、`test_remote_access_config.py`、`container.sh`／`e2e.sh` |

### windows-sop 的腳本

| 種類 | 相依 |
|---|---|
| 外部工具 | WSL 的 `powershell.exe`、Windows 的 `windows-mcp`（dotfiles `tool-table.yaml` 用 mise 的 `pipx:windows-mcp` 裝） |
| 呼叫端 | `windows-mcp-stdio` ← `services.yaml` 的 `proxy.local_stdio` ← `remote_access_mcp.py`；`windows-mcp-http.ps1` 只有 [reference.md](../../skills/windows-sop/reference.md) 的手動流程 |
| 文件 | dotfiles `docs/how-to/windows-skills.md` |
| 測試 | `tests/test_windows_access.py`、`test_windows_mcp_hosts_mcp.py` |

### playwright-extension-attach

| 種類 | 相依 |
|---|---|
| 外部工具 | `playwright-cli` ≥ 0.1.23、`python3`、`--tunnel` 要 `cloudflared` |
| 安裝器（dotfiles） | `home/dot_local/bin/symlink_playwright-extension-attach.tmpl`，勾了 playwright-cli 和 agent-config 才部署 |
| 文件 | dotfiles `docs/how-to/remote-access/browser.md`、`docs/how-to/remote-access/README.md`、`docs/new-machine-setup.md`、`docs/tools.md`、`docs/how-to/windows-skills.md`、`AGENTS.md` |
| 測試 | `tests/test_playwright_extension_attach.py`；dotfiles `script/tests/e2e.sh` 檢查 symlink |
| 相關 MCP | `chrome-devtools` 寫死 9222；9555 的 relay、9222 的 CDP 由 remote-access 的〈本機 port 總表〉分配 |

### gps.ps1、render-report.py

| 腳本 | 呼叫端 | 外部工具 | 測試 |
|---|---|---|---|
| `gps.ps1` | pms-sop 的 [punch.md](../../skills/pms-sop/punch.md)（本機、WSL、ssh 三種跑法） | Windows PowerShell 5.1、Windows 定位權限 | 沒有 |
| `render-report.py` | verify-in-browser、pr-review-and-verify 的收尾 comment；dotfiles `docs/how-to/windows-skills.md` | `uv`（勾 agent-config 時由 mise 裝）、`jsonschema` | `tests/test_browser_verification.py` |

## 後續遷移清單

每項可以單獨開 ticket、單獨做。都照 [ADR 0008](https://github.com/henry5720/dotfiles/blob/main/docs/adr/0008-reuse-official-tools.md)：
新路徑驗過、呼叫端改完、寫好回復方式，才標棄用；移除另開 ticket。CUA 的後續（`cua:remote` 加 call、移除 `--local`）由 dotfiles #494 另提 ticket，不在這裡。

1. **舊 `remote-access mcp` 入口標棄用。**
   先查每台機器四個 client 的實際 MCP 設定還有沒有 `remote-access mcp`（不只 `mcp.yaml`，`claude mcp add` 加的 local scope 也要查），
   以及 Windows 原生 `remote-access.exe` 還有誰叫。沒有呼叫端才在 `--help` 與 SKILL.md 標棄用。回復：`mcp.yaml` 改回舊入口。
2. **`remote-access up/down browser` 能否改成官方 `ssh -L` 加全域 mise Task（#517 已改，實機驗收待做）。**
   比對自動挑 port、多台同時接、`chrome-agent` task 檢查，哪些 Task 表達得了。表達不了的步驟留在腳本，不硬搬。
   驗收：tailnet 內接一台和兩台的獨立 profile，`playwright-cli tab-list` 都看得到分頁，收完沒有殘留轉發。
3. **`ttyd-serve` 的分享步驟不依賴 skill 腳本。**
   dotfiles 的 `ttyd-serve` 印 `remote-access funnel open`，沒裝 agent-config 的機器照著打會失敗。
   選一條：印官方 `tailscale funnel` 指令並在文件寫收尾檢查，或做成 dotfiles 的全域 Task；或文件註明要先裝 agent-config。
4. **查 `windows-mcp-http.ps1` 還有沒有人用。**
   它只服務 ssh 不到那台時的手動流程。近期沒有使用紀錄，就比對 Windows-MCP 官方 HTTP transport 的驗證方式，決定保留或標棄用。
5. **升 `playwright-cli` 時重查官方是否支援遠端 relay。**
   支援了就用官方方式取代 `playwright-extension-attach` 的轉發部分，token 不落地的要求不變；dotfiles 的 symlink 與 e2e 檢查一起改。

`funnel`、`quick-tunnel`、`gps.ps1`、`render-report.py`、`device-access devices`、`mcp` gateway 不列：上表的理由在官方工具補上那一步之前都成立。

## 如何判斷 CUA 能否替換

1. 不經舊入口，先驗官方 CLI，再判斷哪些步驟值得做成共用任務。登入自啟會改持久設定，不能因測試就啟用。
2. Windows 本機與 Linux 經 SSH 到 Windows 分開驗。確認登入桌面、啟動命令返回後仍可獨立查詢、能安全停止本次服務，不接管既有程序。非 UI 驗收不代表已操作桌面。
3. 查完舊 CLI、MCP、文件與安裝器的呼叫端（見上面〈相依關係〉），提供替代步驟和回復方式後才標示棄用。確認沒有依賴後再移除。

## 盤點範圍

基準：agent-config [2d10309](https://github.com/henry5720/agent-config/commit/2d10309c54f0846433ac8a8e0e33eaa612845974)、
dotfiles [ceddeb0](https://github.com/henry5720/dotfiles/commit/ceddeb090781ec302ea197d8450fc364ae4535e8)（兩邊都是 spec 488 的整合分支，合併前可能還沒推上 GitHub）。
從 Git 追蹤的 skills 目錄選出 scripts 子目錄內的檔案，以及目錄外常見腳本副檔名，共 210 個候選檔案（自製 25、上游 185）。
相依關係用 `git grep` 找兩個 repo 裡的腳本名稱，加上 `mcp.yaml`、dotfiles 的 `.chezmoiignore`、`tool-table.yaml`、mise 設定。
沒查的：各台機器上 client 實際的 MCP 設定、這兩個 repo 以外的呼叫端、上游腳本的安全稽核、hooks。

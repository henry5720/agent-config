# windows-sop reference

出問題時才讀。server 本身的坑所有 HTTP 模式都會遇到；經過 Funnel、quick tunnel 的坑在 [tailnet-outside.md](tailnet-outside.md)。

## server 本身

- **從 ssh 起的 server 一啟動就結束**：ssh 進 Windows（或 ssh 進去再叫 `wsl.exe`、`powershell.exe`）是沒有互動桌面的 session，`serve` 在 lifespan 丟 `RuntimeError: No active interactive desktop for physical input control` 就結束（2026-11-05 在 henry-laptop 實測）。所以 `windows-mcp-hosts up` 用 Interactive scheduled task 起，要有人登入著桌面；沒人登入時它先報 `沒有人登入桌面`，不會起到一半。2026-11-05 在 henry-laptop、2026-11-22 在一台客戶的 Windows 主機（PowerShell 5.1，windows-mcp 用 uv tool 裝、經 PATH 找到）用 Interactive task 起成功。
- **server 跑著時換 key 不生效**：`auth --force` 只改 `config.toml`，跑著的 server 繼續收舊 key（2026-11-05 在 henry-laptop 實測舊 key 仍回 `200`）。換 key 一律先停 server；`windows-mcp-hosts key rotate` 重起 server，`windows-mcp-http.ps1` 的 `start`（有 server 在聽就拒絕）和 `rotate` 都是先停再換。
- **`/mcp/` 會 307 轉到 `/mcp`**：有些 client 不跟 POST redirect，所以直接給 `/mcp`。
- **log 在 server 的最小化視窗**：手動 `serve` 不寫檔；`~\.windows-mcp\server.log` 只有 scheduled task 會寫。
- **`serve` 沒帶 `--transport` 時**，會照 `config.toml` 的 transport 起 server。`auth` 會把它寫成 HTTP，所以 stdio 一定要明寫 `--transport stdio`。
- **綁 loopback 時會檢查 `Host` header**：只接受 `localhost`、`127.0.0.1`、`[::1]`。這版沒有可以加 allowed hosts 的選項（`windows_mcp/__main__.py` 的 DNS rebinding 段），綁 `0.0.0.0` 時不檢查。其他值一律回 400，訊息是 Invalid host header。
- **要先建 session**：streamable HTTP 直接打 `tools/list` 不會成功。順序是 POST `initialize` → 從回應 header 取 `Mcp-Session-Id` → 送 `notifications/initialized` → 之後每個請求都帶 `Mcp-Session-Id` header。MCP client 會自己做，手動用 curl 打才要照這個順序。
- **MCP streamable HTTP 用 SSE 回應**（`initialize`、`tools/list` 回 `text/event-stream`）。走 quick tunnel 時某個操作卡住或斷線先懷疑它（見 [tailnet-outside.md](tailnet-outside.md)）。
- **`Snapshot` 有時讀不到視窗**（回 `No windows found`），截圖仍然正常。讀不到就靠截圖加座標點擊。

## `up` 的錯誤訊息

起了一半的東西 `windows-mcp-hosts up` 已經收掉，照訊息處理：

| 訊息 | 代表什麼、怎麼做 |
|---|---|
| `沒有人登入桌面` | 請使用者登入那台桌面（ssh 的那個帳號）再跑 |
| `HostName 要是 ts.net 名稱` | tailscale-serve 的網址從 ssh config 的 HostName 來。ssh config 由 dotfiles 管，回報使用者改；tailscale-serve 真的連不到才在 `hosts.<host>` 改 `mode: ssh-forward` |
| `還沒有常駐 task` | 照 SKILL.md〈別台的 agent〉先問，說好再加 `--create-task` |
| `18000–18099 都被佔了` | 用 `ss -ltnp` 看是誰佔著，回報使用者；要用別的 port 就在 `hosts.<host>` 寫死 `local_port` |
| `被別的程式佔著` | 用 `ss -ltnp` 找出是誰、回報，不換 port、不停別人的程式 |
| `轉發已經開在 <port>` | `--local-port` 換不過去：先 `down` 再 `up --local-port` |
| `已經有別的 tailscale serve 設定` | 那台的設定是別人的，回報使用者，不要蓋掉 |
| `ssh … 跑 PowerShell 沒有回應` | 先確認 `ssh <host>` 連得上、那台是 Windows |
| `驗證沒過`、`起不來` | 看下面〈tailscale-serve 模式〉和〈server 本身〉 |

## tailscale-serve 模式（`windows-mcp-hosts up`／`down`）

查證日期 2026-11-27，看的是 Windows-MCP `main`（commit `ccbe664`，鎖 fastmcp 4.2.5、uvicorn 0.54.0）的原始碼。

- **windows-mcp 只在直接連線來自 `127.0.0.1`／`::1` 時才信 `X-Forwarded-For`**：
  - windows-mcp 的 `IPAllowlistMiddleware` 看的是 ASGI 的 `request.client`（[security.py](https://github.com/CursorTouch/Windows-MCP/blob/ccbe664616e3ce62dc65b3bf98fd0a6b2e12c63e/src/windows_mcp/infrastructure/security.py#L266-L293)）。
  - fastmcp 建 `uvicorn.Config` 時沒改 proxy 設定（fastmcp-slim 4.2.5 的 `server/mixins/transport.py`）。
  - 所以用 uvicorn 的預設：`proxy_headers=True`，`forwarded_allow_ips` 取環境變數 `FORWARDED_ALLOW_IPS`，沒設時是 `127.0.0.1,::1`（uvicorn 0.54.0 的 `config.py`、`middleware/proxy_headers.py`）。只有直接連線來自這兩個位址時，才用 `X-Forwarded-For` 改寫 `request.client`。
  - 影響：`tailscale serve` 從 127.0.0.1 轉進來，帶呼叫端的 tailnet IP，所以 allowlist 要填 agent 機器的 tailnet IP（#137 prototype 看到的 `100.100.7.68` 就是這樣來的）。區網直連 8000 的人來源不是 loopback，偽造 `X-Forwarded-For` 沒用，繞不過 allowlist。
  - 前提：那台沒把 `FORWARDED_ALLOW_IPS` 設成 `*`。那台本機的程式本來就能從 127.0.0.1 偽造，allowlist 擋不了它們，只能靠 key 擋。
- **`--config FILE` 可以放 key**：
  - `windows-mcp serve --config <檔案>` 讀 TOML，支援 `[server]` 的 `transport`、`host`、`port`、`auth_key`，和 `[security]` 的 `ip_allowlist`（[config.py](https://github.com/CursorTouch/Windows-MCP/blob/ccbe664616e3ce62dc65b3bf98fd0a6b2e12c63e/src/windows_mcp/infrastructure/config.py)）。
  - 指令列參數和環境變數優先，都沒給才用設定檔（`__main__.py` 的 `_choose_value`、`_param_explicit`）。所以那台的使用者環境變數裡有 `WINDOWS_MCP_AUTH_KEY` 或 `WINDOWS_MCP_IP_ALLOWLIST` 時，會蓋過設定檔：key 不對時 `up` 驗證會失敗並收掉；allowlist 被蓋掉驗證不一定看得出來，那台不要設這兩個變數。
  - 所以不用包裝腳本：`up` 經 sftp 把 key 放到那台的 `~\.windows-mcp\remote-access.key`，PowerShell 讀完就刪、寫進 `~\.windows-mcp\remote-access.toml`，task 的參數只有 `serve --config <那個檔>`；`down` 會刪掉這個檔。
- **不加 `--allow-insecure-remote`**：
  - prototype 有加。照 `__main__.py`，有 `auth_key` 時綁 `0.0.0.0` 本來就不會被拒絕。
  - `0.0.0.0` 也不做 Host 檢查，加不加行為一樣。
  - 只在實機驗收時確認。
- **key 走 sftp，不走 PowerShell 的 stdin**（2026-11-27 henry-desktop 實測）：
  - `ssh <host> powershell -EncodedCommand …` 讀 `[Console]::In.ReadLine()`，8 次裡有 2 次一直收不到、卡到逾時，長短腳本都會。
  - 改成 `sftp -b -` 把 key 放到那台的 `~\.windows-mcp\remote-access.key`，同一台連傳 5 次都成功。那台的 sshd 要開 sftp subsystem（Windows OpenSSH 預設有）。
- **mise shim 起的 windows-mcp 有 4 層行程**（shim → python → python → 聽 port 的 python）：只殺聽 port 的那個，port 可能還被佔著。`down` 會把命令列帶 `remote-access.toml` 的行程都收掉。
- **常駐 task 不再用時手動刪**：`keep: true` 的 task 在 `down` 之後也留著（在那台的「工作排程器」根目錄看得到 `remote-access-windows-mcp`）。
  先 `windows-mcp-hosts down windows-mcp <host>`，再在那台跑 `Unregister-ScheduledTask -TaskName remote-access-windows-mcp -Confirm:$false`；之後要再用就重新 `up --create-task`。

## ssh 不到那台：手動起 server

agent 在 tailnet 外、ssh 不到那台 Windows，要經 Funnel、quick tunnel 開出去時才用。server 用 `scripts/windows-mcp-http.ps1` 在那台的桌面 PowerShell 起（5.1 或 7，不經 WSL），`--help` 看參數。它保證先停 server 再換 key、key 不印出來。

誰跑：你就在那台 Windows（原生 Windows 的 Claude Code，從使用者桌面開的）時用 PowerShell tool 自己跑；其他情況把指令交給使用者，請他在那台桌面開 PowerShell 貼。動 PowerShell 前先問使用者，客戶的機器每次都問。

那台有 skillshare 時 script 在 `$HOME\.claude\skills\windows-sop\scripts\windows-mcp-http.ps1`。沒有的話先下載（指 `main`：這個 repo 由使用者自己維護；`-UseBasicParsing` 給 5.1 用）：

```powershell
Invoke-WebRequest -UseBasicParsing https://raw.githubusercontent.com/henry5720/agent-config/main/skills/windows-sop/scripts/windows-mcp-http.ps1 -OutFile "$env:TEMP\windows-mcp-http.ps1"
```

下面 `<script>` 是那個路徑。`-ExecutionPolicy Bypass` 是因為下載的檔案會被預設的執行原則擋掉。

1. **起**：

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File <script> start --host <綁的位址>
   ```

   `<綁的位址>`：quick tunnel 用 `127.0.0.1`；Funnel 不改寫 `Host`，用 `0.0.0.0`（預設）。綁 `0.0.0.0` 時它先確認防火牆沒有讓區網連到 8000 的 inbound 規則，有就拒絕。
   完成條件：印出 `server 在 <綁的位址>:8000，key 已複製到剪貼簿（沒有印出來）`。印 `8000 已經有程式在聽` 時看它列的程式：是 windows-mcp 就先跑 `stop` 再起；不是就停下來回報使用者，不要自己停它。
2. **開公開網址、從公網驗**：照 [tailnet-outside.md](tailnet-outside.md)。
3. **交 key**：key 在那台的剪貼簿。請使用者交給對方 agent 的使用者，設成啟動 agent 的 shell 的環境變數 `WINDOWS_MCP_AUTH_KEY`，再開 session。agent 自己讀 key、或把 key 傳到別的服務，都要先取得使用者明說同意。用聊天訊息交的話，用完一定要 `rotate`。`config.toml` 開在畫面上時 key 會被 `Screenshot` 拍進去，真的用記事本開過就立刻關掉。
4. **收**：先照 [tailnet-outside.md〈3. 收〉](tailnet-outside.md#3-收)收掉公開網址，再跑 `powershell -NoProfile -ExecutionPolicy Bypass -File <script> stop`（key 不換）；key 要作廢時改跑 `rotate`（先停，再換 key、設定改回 `127.0.0.1`）。聽 8000 的不是 windows-mcp 時它不停那支，列出 PID 和程式名後 exit 1：照轉達給使用者。
   完成條件：印出 `還在聽 8000 的程式：0（要 0）` 和 `已收掉（key 沒換）`；`rotate` 是 `已收掉，key 已換新`。

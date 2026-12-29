# tailnet 外：把 windows-mcp 開成公開網址

ssh 不到那台 Windows 時才走這條。server 先照 [reference.md〈ssh 不到那台：手動起 server〉](reference.md#ssh-不到那台手動起-server)起好。公開網址誰拿到都能連，擋陌生人的只剩 key：交出網址前從公網驗「不帶 key 401、帶 key 200」，用完一定收掉。

先用 Funnel；那台沒登入使用者的 tailnet，或 Funnel 被拒絕，就用 quick tunnel。兩條的限制、開不起來查什麼，看 dotfiles 的 [tailnet 外](https://github.com/henry5720/dotfiles/blob/main/docs/how-to/remote-access/README.md#tailnet-外)。

| | Funnel | quick tunnel |
|---|---|---|
| server 綁 | `0.0.0.0`（Funnel 不改寫 `Host`，綁 loopback 會回 400） | `127.0.0.1` |
| 對外 port | `443`、`8443`、`10000` 挑沒被佔的 | 不用挑 |
| 要注意 | 剛開時公開 DNS 可能要幾分鐘才查得到 | 官方不支援 SSE：單次請求收得到，長時間開著的 stream 未實測，卡住就改走 Funnel |

## 1. 開

在那台**桌面**的 PowerShell 跑（ssh session 裡開的會跟著 ssh 斷）。你在別台時，把指令交給使用者貼，請他開著別關；你就在那台時背景跑。

```powershell
(Get-Process tailscale,cloudflared -ErrorAction SilentlyContinue | Measure-Object).Count   # 要 0；不是 0 就是有人開著，停下問使用者
tailscale funnel --https=<對外 port> 8000
# 或 quick tunnel。沒裝先 winget install --exact --id Cloudflare.cloudflared；剛裝完 PATH 還沒更新，用完整路徑
& 'C:\Program Files (x86)\cloudflared\cloudflared.exe' tunnel --url http://127.0.0.1:8000 --http-host-header localhost
```

完成條件：拿到 `https://<機器>.<tailnet>.ts.net:<對外 port>` 或 `https://<隨機>.trycloudflare.com`。印的是 admin console 連結時，請使用者開好 Funnel 權限再重跑。

## 2. 從公網驗

用公開 DNS 查到的 IP 打：在 tailnet 內查 ts.net 名稱會拿到 tailnet IP，驗不到公網那條路。key 寫進暫存檔帶，不進指令列、不印出來。

從 agent 這台（Linux、macOS、WSL）：

```bash
url='<公開網址>'
host=${url#https://}; port=${host##*:}; [ "$port" = "$host" ] && port=443; host=${host%%:*}
ip=$(curl -s "https://cloudflare-dns.com/dns-query?name=$host&type=A" -H 'accept: application/dns-json' \
  | python3 -c 'import sys,json;print(([a["data"] for a in json.load(sys.stdin).get("Answer",[]) if a["type"]==1] or [""])[-1])')
probe() {
  curl -s -m 30 -o /dev/null -w '%{http_code}\n' --resolve "$host:$port:$ip" \
    -X POST -H 'Accept: application/json, text/event-stream' -H 'Content-Type: application/json' \
    -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"probe","version":"0"}}}' \
    "$@" "$url/mcp"
}
hdr=$(mktemp)
(. ~/.config/windows-mcp/auth.env && printf 'Authorization: Bearer %s\n' "$WINDOWS_MCP_AUTH_KEY") > "$hdr"
echo "ip=$ip"; probe; probe -H "@$hdr"; rm -f "$hdr"
```

你就在那台 Windows（`<script>` 是 `windows-mcp-http.ps1` 的路徑）。body 走暫存檔，因為 Windows PowerShell 5.1 傳給外部程式時會吃掉參數裡的雙引號：

```powershell
$u = [uri]'<公開網址>'
$ip = ((Invoke-RestMethod "https://cloudflare-dns.com/dns-query?name=$($u.Host)&type=A" -Headers @{accept = 'application/dns-json'} -TimeoutSec 10).Answer | Where-Object type -eq 1 | Select-Object -Last 1).data
if (-not $ip) { 'ip=空：公開 DNS 查不到'; return }
$hdr = New-TemporaryFile; $body = New-TemporaryFile
try {
  powershell -NoProfile -ExecutionPolicy Bypass -File <script> auth-header | Set-Content $hdr -Encoding ascii -NoNewline
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"probe","version":"0"}}}' | Set-Content $body -Encoding ascii -NoNewline
  $probe = { param([string[]]$more) curl.exe -s -m 30 -o NUL -w '%{http_code}' --resolve "$($u.Host):$($u.Port):$ip" -X POST -H 'Accept: application/json, text/event-stream' -H 'Content-Type: application/json' -d "@$body" @more "$($u.AbsoluteUri.TrimEnd('/'))/mcp" }
  "ip=$ip 不帶 key=$(& $probe @()) 帶 key=$(& $probe @('-H', "@$hdr"))"
} finally { Remove-Item $hdr, $body }
```

完成條件：有 IP，不帶 key `401`、帶 key `200`。剛開的網址隔幾秒重跑；五分鐘還不對就照第 3 步收掉，再查：

- `400`：`Host` 沒對好，看上面表格的〈server 綁〉。
- `5xx`：tunnel 通了、8000 沒有程式在聽，或 port 打錯。
- `403 … not in the IP allowlist`：windows-mcp 看到的來源不是你以為的那個。uvicorn 信任 127.0.0.1 帶的 `X-Forwarded-For`，來源會變成外部 IP，所以這條路不能用 `--ip-allowlist`。

## 3. 收

請使用者在那個視窗按 Ctrl+C，再貼這行（你就在那台時自己跑）。斷掉 ssh 或 WSL 那端不會停掉 Windows 上的行程，所以一定要看行程數；`tailscale` 只對到 CLI，不會停掉 tailscale 本身：

```powershell
Get-Process tailscale,cloudflared -ErrorAction SilentlyContinue | Stop-Process -Force; (Get-Process tailscale,cloudflared -ErrorAction SilentlyContinue | Measure-Object).Count
```

完成條件：印 `0`，**而且**重跑第 2 步，不帶 key 那次是 `000`（Funnel）、`530`（quick tunnel）或公開 DNS 查不到。`tailscale funnel status` 不算數：前景 Funnel 不列在裡面，印 `No serve config` 時公網可能還通。接著回 reference.md 收 server。

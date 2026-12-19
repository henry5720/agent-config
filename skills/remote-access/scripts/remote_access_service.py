"""照 services.yaml 在別台起、收、查服務：up、down、ps。

  remote-access up <服務> <host> [--create-task] [--key-env <變數>] [--local-port <port>] [--dry-run]
  remote-access down <服務> <host> [--dry-run]
  remote-access ps [<服務> [<host>]] [--key-env <變數>]

<服務> 是控制端私人 services.yaml 的 services 底下的名稱；<host> 是 ssh config 的 Host。

up（tailscale-serve 模式）：經 ssh 確認那台有人登入桌面（needs_desktop）→ key 經 sftp 放到那台、寫進設定檔 →
`schtasks /run` 常駐的 Interactive task 起 server → `tailscale serve --bg` → 從這邊打 ts.net 網址驗證
（不帶 key、帶 key 各回 verify 寫的碼）。驗證不過就收掉起了一半的東西、exit 1。已經起好而且驗證過就只回報。
成功時印 mcp.yaml 裡網址對得上的 MCP 名稱。
第一次在那台建常駐 task 要加 --create-task（它會一直留在那台，先問使用者）。

down：停 task 和聽那個 port 的服務行程、關掉轉到那個 port 的 serve、刪掉那台的設定檔（裡面有 key）；
task 照 keep 留著或刪掉（keep: false 的 task 由 up 自己建，不用 --create-task）。本來就沒開也 exit 0。
services.yaml 的 hosts.<host> 可以蓋掉個別 host 的欄位，例如客戶機器的 start 改 keep: false。

up（ssh-forward 模式，services.yaml 的 hosts.<host> 設 mode: ssh-forward）：server 綁 127.0.0.1、不設 allowlist、
不開 serve；agent 這台開 ssh ControlMaster，-L 把 local_port 轉到那台的 port，從 http://127.0.0.1:<local_port> 驗證。
local_port 是 auto 時從 18000–18099 挑沒被佔、也沒記給別台的 port；寫死的 local_port 被別的程式佔著就報錯、說出是誰，不換 port。
--local-port 這次 up 改用那個 port，被佔時一樣報錯（browser 要給 chrome-devtools MCP 時轉到 9222）。
down 多做 ssh -O exit；轉發開著沒看 ssh -O check。
ControlMaster 的 socket、每台挑到的 port 和用的 key 變數（<服務>-<host>.json）在 ~/.local/state/remote-access/。

沒有 key 的服務（browser）：不送 key、不寫設定檔，只 `schtasks /run` 叫起服務的 skill 建好的 task，
task 不在就報錯（remote-access 不建）；那台已經在聽（使用者開著的 Chrome）就不叫 task、只開轉發；
命令列對得上 match 的行程開著卻沒聽 port（chrome-agent profile 沒帶 9222）就請使用者先關掉。驗證打 verify.path 要回 expect_without。
verify.same_as_host 是 JSON 欄位名稱：這台經轉發打到的那個欄位，要跟那台自己打 127.0.0.1:<port> 的一樣，
不一樣就是接到別支，收掉轉發、報錯（browser 的 webSocketDebuggerUrl 只比路徑 /devtools/browser/<guid>）。
那台查不到值（ssh 斷、逾時）時是「比對不了」：轉發留著、exit 1，不當成接錯。
stop.keep_running 的服務 down 只關轉發，服務留在那台（browser 的 Chrome 和分頁留給使用者）。

mode: herdr 的服務（cua）沒有 port：up、down、ps 的做法和 `remote-access call` 在 remote_access_cua.py。

ps：查這台 up 過的（服務、host）：up 成功時記到 ~/.local/state/remote-access/connected，down 收乾淨時刪掉。
記錄只決定查哪幾台，在不在跑照樣即時查（tailscale-serve 模式查那台的 serve 狀態、port 有沒有在聽；ssh-forward 模式查 ssh -O check），
列出服務、host、mode、網址或本機 port、MCP 名稱、驗證結果；ssh 連不上、逾時、沒在跑也列出來。多台同時查，每台最多等 REMOTE_ACCESS_PROBE_TIMEOUT 秒
（跟 docker-machine ls 一樣：連上後 PowerShell 卡住時 ConnectTimeout 管不到）。只查不動那台。
不逐台掃 ssh config：太慢，也會到客戶機器跑 PowerShell（#157）。ps <服務> <host> 直接查那台，不看記錄。
auth.env 沒有 key 就不驗證。

key 每次從 agent 這台的 ~/.config/windows-mcp/auth.env 讀（變數名看 services.yaml 的 key.env，--key-env 可以改），
不讀環境變數、不接受從參數輸入；
不出現在任何指令參數、task 定義、輸出裡。送去 Windows 的 PowerShell 一律用 -EncodedCommand，
那邊只回 ASCII 的 key=value 行，不受 Big5、CLIXML 影響。

環境變數：
  REMOTE_ACCESS_SERVICES       整份指定另一個服務配置檔（不合併、不 fallback）
  EXPOSE_PORT_PROBE_INTERVAL   驗證時每次重試間隔秒數，預設 3（測試設 0）
  REMOTE_ACCESS_MCP_FILE       找 MCP 名稱用的 mcp.yaml，預設 ~/.config/skillshare/mcp.yaml
  REMOTE_ACCESS_PROBE_TIMEOUT  ps、up 查一台最多等幾秒，預設 15（測試設短）
"""
import argparse
import base64
import concurrent.futures
import contextlib
import io
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from remote_access_auth_env import auth_env_path, load_key
from remote_access_common import probe as probe_url, run, say, verify
from remote_access_config import load_services
from remote_access_target import reject_local_abbreviations
ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# key 會寫進 TOML 字串，只收不用跳脫的字元
KEY_RE = re.compile(r"[A-Za-z0-9._~+/=-]{16,}")
TASK_NAME_RE = re.compile(r"[A-Za-z0-9._-]+")
# local_port: auto 時 forward 從這段挑（remote-access SKILL.md 本機 port 總表）
AUTO_PORTS = range(18000, 18100)
# verify.same_as_host、verify.path 會拼進 PowerShell
FIELD_RE = re.compile(r"[A-Za-z0-9_-]+")
PATH_RE = re.compile(r"/[A-Za-z0-9/._-]*")


def die(msg):
    say(msg)
    sys.exit(1)


def mcp_name(url):
    """mcp.yaml 裡 url 是這個網址的條目名稱；沒有回空字串。"""
    import yaml
    path = Path(os.environ.get("REMOTE_ACCESS_MCP_FILE") or Path.home() / ".config" / "skillshare" / "mcp.yaml")
    try:
        servers = yaml.safe_load(path.read_text())["servers"] or {}
    except (OSError, KeyError, TypeError, yaml.YAMLError):
        return ""
    return next((name for name, s in servers.items() if (s or {}).get("url") == url), "")


def svc_mcp(svc):
    """services.yaml 寫死的 MCP 名稱。有 mcp_local_port 的（chrome-devtools 寫死 9222）只在轉到那個 port 時算數。"""
    want = svc.get("mcp_local_port")
    return svc.get("mcp") if want is None or want == svc.get("local_port") else ""


def say_mcp(svc, url, key_env, host):
    # services.yaml 的 mcp 寫死名稱：stdio 的 MCP（chrome-devtools、remote-access mcp）在 mcp.yaml 沒有 url 可以對
    name = svc_mcp(svc) or mcp_name(url)
    if not name and svc.get("mcp_local_port"):
        want = svc["mcp_local_port"]
        say(f"{svc['mcp']} 只接 127.0.0.1:{want}，這個 port 沒有 MCP：直接連 http://127.0.0.1:{svc['local_port']}"
            f"（要用 {svc['mcp']} 就 down 後 up 加 --local-port {want}）")
    elif name and "proxy" in svc:
        say(f"MCP：{name}，工具帶 host: {host}（session 裡的 {name} 只有 list_hosts 時打 /mcp 重連一次，之後不用）")
    elif name:
        say(f"MCP：{name}" + (f"（key 用 {key_env}）" if key_env else "") + "，在 session 裡打 /mcp 重連")
    else:
        say(f"mcp.yaml 沒有網址是 {url} 的條目：用 skillshare mcp add 加一筆（bearerToken fromEnv {key_env}），"
            "sync 後在 session 裡打 /mcp 重連")


def ssh_hosts():
    """離線列具名 Host 與 Include 候選；不執行 Match exec，連線仍交給 SSH。"""
    from remote_access_ssh import inventory
    return inventory()["aliases"]


def ssh_hostname(host):
    for line in run(["ssh", "-G", host]).stdout.splitlines():
        if line.startswith("hostname "):
            return line.split(None, 1)[1].strip()
    return ""


def tailnet_ip(name):
    out = run(["tailscale", "ip", "-4", name]).stdout.strip().splitlines()
    try:
        return str(ipaddress.IPv4Address(out[0].strip())) if out else ""
    except ValueError:
        return ""


# ==========================================================================
# 送去 Windows 的 PowerShell。@PORT@ 這類佔位在 ps_script 換掉；值都先驗過格式，不會拼出指令
# ==========================================================================

PS_PRELUDE = r"""
$ProgressPreference = 'SilentlyContinue'
$Port = @PORT@
$Task = '@TASK@'
$Match = '@MATCH@'
$Cfg = Join-Path $HOME '.windows-mcp\remote-access.toml'
$KeyFile = Join-Path $HOME '.windows-mcp\remote-access.key'
function Listeners {
  @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) | ForEach-Object { $_.OwningProcess } |
    Select-Object -Unique | ForEach-Object { Get-CimInstance Win32_Process -Filter "ProcessId = $_" }
}
# 呼叫端一律寫 @(Ours)：函式回傳會把陣列攤開，只剩一個時 5.1 的 CimInstance 沒有 .Count（2026-11-27 實測）
function Ours { @(Listeners | Where-Object { $_.CommandLine -match $Match }) }
# 轉到這個 port 的 serve 是我們的；shortcut: 有別的 serve 設定就當成衝突，不細分 port、路徑
function ServeState {
  $s = (tailscale serve status --json 2>$null | Out-String)
  if ($s -match "127\.0\.0\.1:$Port") { 'ours' } elseif ($s -match '"Proxy"') { 'other' } else { 'none' }
}
"""

PS_PROBE = r"""
$me = $env:USERNAME
$d = @(Get-CimInstance Win32_Process -Filter "Name='explorer.exe'" | Where-Object {
  $_.SessionId -ge 1 -and (Invoke-CimMethod -InputObject $_ -MethodName GetOwner).User -eq $me }).Count
"desktop=$d"
"task=$(if (Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue) { 1 } else { 0 })"
$l = @(Listeners)
# 程式名的非 ASCII 換成 ?：win() 只收 ASCII 行，整行丟掉會被當成沒人佔 port
if (-not $l.Count) { 'listen=none' }
elseif ($l | Where-Object { $_.CommandLine -notmatch $Match }) { 'listen=other:' + ((($l | ForEach-Object { "$($_.ProcessId)/$($_.Name)" }) -join ',') -replace '[^\x20-\x7e]', '?') }
else { 'listen=ours' }
"serve=$(ServeState)"
# 命令列對得上 $Match 的行程有幾個：browser 的 chrome-agent profile 開著但沒聽 port 時要分辨出來
"procs=$(@(Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match $Match }).Count)"
"""

# 沒有 key 的服務：task 由服務的 skill 建好，這裡只叫起、等它聽 port
PS_RUN = r"""
if (-not (Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue)) { 'error=notask'; exit 1 }
schtasks /run /tn $Task *> $null
for ($i = 0; $i -lt 30 -and -not @(Ours).Count; $i++) { Start-Sleep -Seconds 1 }
if (-not @(Ours).Count) { 'error=nolisten'; exit 1 }
'started=1'
"""

# 那台自己打 127.0.0.1:<port><path>，回 JSON 的 @FIELD@ 欄位
PS_IDENTITY = r"""
$v = try { [string](Invoke-RestMethod "http://127.0.0.1:$Port@PATH@" -TimeoutSec 5).'@FIELD@' } catch { '' }
'id=' + ($v -replace '[^\x20-\x7e]', '?')
"""

# key 從 sftp 放上來的暫存檔讀、讀完就刪，寫進只有 server 讀的設定檔；task 的參數只有設定檔路徑
PS_START = r"""
$create = @CREATE@
$serve = @SERVE@
$key = if (Test-Path -LiteralPath $KeyFile) { (Get-Content -LiteralPath $KeyFile -Raw).Trim() } else { '' }
Remove-Item -LiteralPath $KeyFile -Force -ErrorAction SilentlyContinue
if (-not $key) { 'error=nokey'; exit 1 }
New-Item -ItemType Directory -Force -Path (Split-Path $Cfg) | Out-Null
$toml = "[server]`ntransport = `"streamable-http`"`nhost = `"@BIND@`"`nport = $Port`nauth_key = `"$key`"`n" + @SECURITY@
[IO.File]::WriteAllText($Cfg, $toml)
if (-not (Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue)) {
  if (-not $create) { 'error=notask'; exit 1 }
  # 先找 dotfiles 用 mise 裝的 shim，沒有再找 PATH 上的（同 windows-mcp-http.ps1）
  $exe = Join-Path $env:LOCALAPPDATA 'mise\shims\windows-mcp.exe'
  if (-not (Test-Path -LiteralPath $exe)) { $exe = (Get-Command windows-mcp -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source }
  if (-not $exe) { 'error=noexe'; exit 1 }
  $action = New-ScheduledTaskAction -Execute $exe -Argument "serve --config `"$Cfg`""
  $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive
  $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
  Register-ScheduledTask -TaskName $Task -Action $action -Principal $principal -Settings $settings | Out-Null
  if (-not (Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue)) { 'error=taskcreate'; exit 1 }
}
schtasks /run /tn $Task *> $null
for ($i = 0; $i -lt 30 -and -not @(Ours).Count; $i++) { Start-Sleep -Seconds 1 }
if (-not @(Ours).Count) { 'error=nolisten'; exit 1 }
if ($serve) {
  tailscale serve --bg "http://127.0.0.1:$Port" *> $null
  if ((ServeState) -ne 'ours') { 'error=serve'; exit 1 }
}
'started=1'
"""

PS_STOP = r"""
$keep = @KEEP@
$was = 0
if (Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue) { Stop-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue }
$l = @(Ours)
if ($l.Count) { $was = 1; $l | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue } }
# mise shim 起的 windows-mcp 有好幾層行程，只殺聽 port 的那個不一定放掉 port；命令列帶這份設定檔的都收
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and $_.CommandLine.Contains($Cfg) } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
for ($i = 0; $i -lt 10 -and @(Ours).Count; $i++) { Start-Sleep -Seconds 1 }
if ((ServeState) -eq 'ours') { $was = 1; tailscale serve --https=443 off *> $null }
Remove-Item -LiteralPath $Cfg, $KeyFile -Force -ErrorAction SilentlyContinue
if (-not $keep) { Unregister-ScheduledTask -TaskName $Task -Confirm:$false -ErrorAction SilentlyContinue }
"was_running=$was"
"""


def ps_script(action, body, svc, **extra):
    values = {"PORT": str(svc["port"]), "TASK": svc["task"]["name"], "MATCH": svc["match"], **extra}
    script = f"# remote-access:{action}\n" + PS_PRELUDE + body
    for k, v in values.items():
        script = script.replace(f"@{k}@", v)
    return script


def win(host, script, timeout=None):
    """經 ssh 在那台跑 PowerShell，回 (exit code, {key: value})。只認 ASCII 的 key=value 行，其他（CLIXML、中文）略過。

    超過 timeout 秒回 (124, {"timeout": "1"})。
    """
    encoded = base64.b64encode(script.encode("utf-16-le")).decode()
    try:
        p = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, "powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace", timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return 124, {"timeout": "1"}
    out = {}
    for line in p.stdout.splitlines():
        m = re.fullmatch(r"([a-z_]+)=([\x20-\x7e]*)", line.strip())
        if m:
            out[m.group(1)] = m.group(2)
    return p.returncode, out


def put_key(host, key):
    """經 sftp 把 key 放到那台的 ~/.windows-mcp/remote-access.key，PS_START 讀完就刪。

    不走 PowerShell 的 stdin：2026-11-27 henry-desktop 實測，經 ssh 讀 [Console]::In 約四次卡一次。"""
    with tempfile.TemporaryDirectory() as d:  # 目錄 700，離開就刪
        local = Path(d) / "key"
        local.write_text(key)
        p = subprocess.run(
            ["sftp", "-q", "-b", "-", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host],
            input=f'-mkdir .windows-mcp\nput "{local}" .windows-mcp/remote-access.key\n',
            capture_output=True, text=True, errors="replace",
        )
    return p.returncode == 0


# ==========================================================================
# ssh-forward 模式：ssh -L + ControlMaster。socket 放 agent 這台的 state 目錄
# ==========================================================================

def state_dir():
    d = Path.home() / ".local" / "state" / "remote-access"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def control_socket(host, svc):
    return str(state_dir() / f"{svc['name']}-{host}.sock")


def recorded():
    """這台 up 過、還沒 down 的 [(服務, host)]。"""
    path = state_dir() / "connected"
    pairs = [tuple(l.split()) for l in path.read_text().splitlines()] if path.exists() else []
    return list(dict.fromkeys(p for p in pairs if len(p) == 2))


def set_recorded(service, host, on, svc=None, key_env=None):
    """記下或刪掉這台 up 過的（服務、host）。on 時連 forward 挑到的 port、用的 key 變數一起記，給 ps、mcp 用。"""
    pairs = [p for p in recorded() if p != (service, host)] + ([(service, host)] if on else [])
    (state_dir() / "connected").write_text("".join(f"{s} {h}\n" for s, h in pairs))
    path = saved_path(service, host)
    if on and svc:
        port = svc["local_port"] if svc["mode"] == "ssh-forward" else None
        path.write_text(json.dumps({"local_port": port, "key_env": key_env}))
    elif not on:
        path.unlink(missing_ok=True)


def saved_path(service, host):
    return state_dir() / f"{service}-{host}.json"


def saved(service, host):
    """up 時記下的 {local_port, key_env}；沒有回 {}。"""
    try:
        data = json.loads(saved_path(service, host).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def pick_port(service, host, current):
    """local_port: auto 的 forward 挑 port：current 沒人聽就留著用，不然從 AUTO_PORTS 挑沒人聽、也沒記給別台的。"""
    taken = {saved(*p).get("local_port") for p in recorded() if p != (service, host)}
    for port in [current, *AUTO_PORTS]:
        if port in AUTO_PORTS and port not in taken and not port_owner(port):
            return port
    die(f"{AUTO_PORTS.start}–{AUTO_PORTS.stop - 1} 都被佔了：用 ss -ltnp 看是誰，或在 services.yaml 的 hosts.{host} 寫死 local_port")


def forward_alive(host, svc):
    """ssh-forward 模式的轉發開著沒（ssh -O check）。"""
    return run(["ssh", "-S", control_socket(host, svc), "-O", "check", host]).returncode == 0


def forward_open(host, svc):
    """開 ControlMaster 轉發，回 (成功, ssh 的錯誤訊息)。"""
    # -f 之後 ssh 留在背景還拿著 stderr，用 pipe 會等不到結束，改寫暫存檔
    with tempfile.TemporaryFile("w+") as err:
        code = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes", "-o", "ControlPersist=yes",
             "-f", "-N", "-M", "-S", control_socket(host, svc),
             "-L", f"127.0.0.1:{svc['local_port']}:127.0.0.1:{svc['port']}", host],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err,
        ).returncode
        err.seek(0)
        return code == 0, err.read().strip()


def forward_close(host, svc):
    run(["ssh", "-S", control_socket(host, svc), "-O", "exit", host])


def port_owner(port):
    """agent 這台的 127.0.0.1:port 有人聽就回是誰（pid/程式），沒人聽回 None。"""
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return None
        except OSError:
            pass
    try:
        out = run(["ss", "-ltnpH", f"sport = :{port}"]).stdout
    except FileNotFoundError:
        out = ""
    users = re.findall(r'\("([^"]+)",pid=(\d+)', out)
    return "、".join(f"{pid}/{name}" for name, pid in users) or f"看不出是哪個程式，用 ss -ltnp | grep {port} 查"


def probe(host, svc):
    return win(host, ps_script("probe", PS_PROBE, svc), timeout=float(os.environ.get("REMOTE_ACCESS_PROBE_TIMEOUT", "15")))[1]


def stop(host, svc):
    forwarded = svc["mode"] == "ssh-forward" and forward_alive(host, svc)
    if forwarded:
        forward_close(host, svc)
    if svc["keep_running"]:
        return forwarded, not forward_alive(host, svc)
    _, out = win(host, ps_script("stop", PS_STOP, svc, KEEP="$true" if svc["task"]["keep"] else "$false"))
    after = probe(host, svc)
    # 查不到（ssh 連不上、逾時）不算收乾淨，不然 down 會刪掉記錄、把還在跑的藏起來
    clean = bool(after) and "timeout" not in after and after.get("listen") != "ours" and after.get("serve") != "ours"
    if svc["mode"] == "ssh-forward":
        clean = clean and not forward_alive(host, svc)
    return forwarded or out.get("was_running") == "1", clean


# ==========================================================================
# 子命令
# ==========================================================================

def resolve(args):
    """查服務定義和 host，不認得就列出可用的。回整理好的服務定義。"""
    services = load_services()
    if args.service not in services:
        die(f"不認得的服務：{args.service}。可用的：{'、'.join(services)}")
    hosts = ssh_hosts()
    if args.host not in hosts:
        die(f"不認得的 host：{args.host}（ssh config 的 Host）。可用的：{'、'.join(hosts) or '（~/.ssh/config 沒有 Host）'}")
    svc = dict(services[args.service])
    # 個別 host 的覆寫：hosts.<host> 底下的欄位整個蓋掉服務定義的同名欄位（例如 serve 連不到的改 mode: ssh-forward）
    svc.update((svc.pop("hosts", None) or {}).get(args.host) or {})
    svc["name"] = args.service
    if svc.get("mode") not in PS_BY_MODE:
        die(f"{args.service} 在 {args.host} 的 mode 是 {svc.get('mode')}：只支援 {'、'.join(PS_BY_MODE)}")
    if svc["mode"] == "herdr":
        return {**svc, "verify": {"path": ""}}  # 沒有 port、task；remote_access_cua 只用到 mode
    if svc["mode"] == "ssh-forward":
        if not svc.get("local_port"):
            die(f"{args.service} 要有 local_port 才能走 forward（數字或 auto，本機 port 照 remote-access 的本機 port 總表）")
        svc["auto_port"] = svc["local_port"] == "auto"
        # up 時再決定的 port：auto 先當 AUTO_PORTS 第一個（up 時挑），寫死的就是那個
        svc["want_port"] = AUTO_PORTS.start if svc["auto_port"] else int(svc["local_port"])
        # 其他時候用 up 記下的（auto 挑到的、或 up --local-port 指定的），沒記過才用 want_port
        svc["local_port"] = int(saved(args.service, args.host).get("local_port") or svc["want_port"])
    # shortcut: 只支援第一個 start 是 Windows 的 task；ssh 起法、依序嘗試等需要時再加
    task = next((s["task"] for s in svc.get("start", []) if "task" in s), None)
    if not task or not TASK_NAME_RE.fullmatch(task.get("name", "")):
        die(f"{args.service} 的 start 要有 task（name 只能英數和 ._-）")
    svc["task"] = {"name": task["name"], "keep": bool(task.get("keep", True))}
    svc["port"] = int(svc["port"])
    svc["match"] = re.sub(r"[^A-Za-z0-9._-]", "", svc.get("stop", {}).get("match", args.service))
    svc["keep_running"] = bool(svc.get("stop", {}).get("keep_running"))
    same = svc["verify"].get("same_as_host")
    if same and not (FIELD_RE.fullmatch(same) and PATH_RE.fullmatch(svc["verify"].get("path", "/"))):
        die(f"{args.service} 的 verify.same_as_host 只能英數和 _-，path 只能英數和 /._-")
    return svc


def local_json(url):
    """這台打 url 回的 JSON（dict）；連不上或不是 JSON 回 {}。"""
    try:
        data = json.loads(run(["curl", "-s", "-m", "5", url]).stdout)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def verify_service(host, svc, base, key_env):
    """有 key 照 verify（不帶、帶 key 各回 verify 寫的碼）；沒 key 只打不帶的。再照 same_as_host 比對是不是那台的。"""
    v = svc["verify"]
    url = base + v.get("path", "/")
    # 回 True／False；same_as_host 那台查不到值時回 None（比對不了，不代表接錯）
    if "key" in svc:
        if not verify(verify_check(svc, key_env), base, public_dns=False):
            return False
    else:
        code = probe_url(url, "", [])
        say(f"驗證：{url} 回 {code}（要 {v['expect_without']}）")
        if code != str(v["expect_without"]):
            return False
    field = v.get("same_as_host")
    if not field:
        return True
    seen = local_json(url)
    code, out = win(host, ps_script("identity", PS_IDENTITY, svc, PATH=v.get("path", "/"), FIELD=field),
                    timeout=float(os.environ.get("REMOTE_ACCESS_PROBE_TIMEOUT", "15")))
    theirs = out.get("id", "")
    if not theirs:
        why = "逾時" if "timeout" in out else "ssh 連不上" if code == 255 else \
            f"那台打 127.0.0.1:{svc['port']}{v.get('path', '/')} 沒拿到 {field}"
        say(f"比對不了：{host} 自己的 {field} 查不到（{why}）")
        return None
    mine = printable(seen.get(field, ""))
    if same_target(mine, theirs):
        say(f"比對：{url} 的 {field} 跟 {host} 自己的是同一支（{urlsplit(theirs).path or theirs}），接到的是 {host} 那支")
        return True
    say(f"比對：{url} 接到的不是 {host} 那支（{field}：這台看到 {mine or '空的'}，"
        f"{host} 自己的是 {theirs}；這台看到的 User-Agent：{printable(seen.get('User-Agent', '')) or '空的'}）")
    return False


def printable(value):
    """要印出來的、別台回的字串：非 ASCII 和控制字元換成 ?（同 PS_IDENTITY）。"""
    return re.sub(r"[^\x20-\x7e]", "?", str(value))


def same_target(mine, theirs):
    """URL 只比路徑：Chrome 的 webSocketDebuggerUrl 的 host:port 跟著請求的 Host 變，
    /devtools/browser/<guid> 才是那支 Chrome（2026-11-28 company-ec2 實測，local_port 跟 port 不同時整串一定不一樣）。"""
    ident = lambda u: urlsplit(u).path if "://" in u else u
    return bool(mine) and ident(mine) == ident(theirs)


def verify_check(svc, key_env):
    """給 verify 的參數：照服務定義的 verify，key 從環境變數 key_env 讀（呼叫前由 export_key 放進去）。"""
    v = svc["verify"]
    curl_args = [a for h in v.get("headers", []) for a in ("-H", h)]
    if "body" in v:
        curl_args += ["-X", "POST", "--data-raw", v["body"]]
    return SimpleNamespace(
        path=v.get("path", "/"), expect_without=str(v["expect_without"]), expect_with=str(v["expect_with"]),
        # header 指令只引用變數名稱，key 不進參數
        auth_header_cmd=f'printf "Authorization: Bearer %s\\n" "${key_env}"', curl_args=curl_args,
    )


def export_key(key_env, key=None):
    """verify 的 curl 經 printf "$<key_env>" 拿 key，所以放進這個程序的環境變數（只影響它和子程序，不動 shell、session）。

    沒給 key 就從 auth.env 讀；回傳放進去的 key，空字串是 auth.env 沒有。
    """
    key = load_key(key_env) if key is None else key
    if key:
        os.environ[key_env] = key
    return key


def cmd_up(args):
    svc = resolve(args)
    if svc["mode"] == "herdr":
        return cua().cmd_up(args)
    keyed = "key" in svc
    key_env = (args.key_env or svc["key"]["env"]) if keyed else None
    if keyed and not ENV_NAME_RE.fullmatch(key_env):
        die(f"--key-env 要是環境變數名稱：{key_env}")
    key = export_key(key_env) if keyed else ""
    if keyed and not key:
        die(f"{auth_env_path()} 沒有 {key_env}：先跑 remote-access key init")
    if keyed and not KEY_RE.fullmatch(key):
        die(f"{key_env} 的 key 格式不對：至少 16 字元，只能英數和 ._~+/=-")
    forward = svc["mode"] == "ssh-forward"
    allow = []
    if args.local_port is not None and not forward:
        die(f"--local-port 只用在 ssh-forward 模式：{args.service} 在 {args.host} 是 {svc['mode']}")
    if args.local_port is not None and not 0 < args.local_port < 65536:
        die(f"--local-port 要是 1–65535：{args.local_port}")
    # ssh -O check 只看這台的 socket，dry-run 也查
    alive = forward and forward_alive(args.host, svc)
    want = args.local_port if args.local_port is not None else None if svc.get("auto_port") else svc.get("want_port")
    if alive and want not in (None, svc["local_port"]):
        die(f"{args.service} 在 {args.host} 的轉發已經開在 {svc['local_port']}（要 {want}）：要換 port 先 down {args.service} {args.host} 再 up")
    if forward and args.local_port is not None:
        svc["local_port"] = args.local_port
    elif forward and not alive and not args.dry_run:
        svc["local_port"] = pick_port(args.service, args.host, svc["local_port"]) if svc["auto_port"] else svc["want_port"]
    if forward:
        url = f"http://127.0.0.1:{svc['local_port']}"
    else:
        hostname = ssh_hostname(args.host)
        if not hostname.endswith(".ts.net"):
            die(f"{args.host} 在 ssh config 的 HostName 要是 ts.net 名稱，serve 網址從它來（現在是 {hostname or '空的'}）")
        for name in svc.get("allow", []):
            ip = tailnet_ip(name)
            if not ip:
                die(f"tailscale ip -4 {name} 查不到 IP：services.yaml 的 allow 要是 tailnet 裡的機器名稱")
            allow.append(ip)
        if not allow:
            die(f"{args.service} 的 allow 是空的：tailscale-serve 模式要列允許連進來的 agent 機器")
        url = f"https://{hostname}"
    path = svc["verify"].get("path", "/")
    key_from = f"，key 從 {key_env}" if keyed else "，沒有 key"
    if args.dry_run and forward:
        say(f"[dry-run] {args.host}：{svc['task']['name']} task 起 {args.service}（127.0.0.1:{svc['port']}），"
            f"ssh ControlMaster 轉發 → {url}{path}{key_from}")
        return
    if args.dry_run:
        say(f"[dry-run] {args.host}：{svc['task']['name']} task 起 {args.service}（0.0.0.0:{svc['port']}，"
            f"allowlist {','.join(allow)}），tailscale serve → {url}{path}{key_from}")
        return

    state = probe(args.host, svc)
    if not state or "timeout" in state:
        die(f"ssh {args.host} 跑 PowerShell 沒有回應{'（逾時）' if state else ''}：先確認 ssh {args.host} 連得上、那台是 Windows")
    if svc.get("needs_desktop") and state.get("desktop", "0") in ("", "0"):
        die(f"{args.host} 沒有人登入桌面：請先登入 {args.host} 的桌面（ssh 的那個帳號），再跑一次")
    if state.get("listen", "").startswith("other"):
        die(f"{args.host} 的 {svc['port']} 被別的程式佔著（{state['listen'][len('other:'):]}）：請使用者處理，不自動換 port")
    if state.get("serve") == "other" and not forward:
        die(f"{args.host} 已經有別的 tailscale serve 設定：先在那台 tailscale serve status 看是誰在用")
    forwarded = alive
    if forward and not forwarded:
        owner = port_owner(svc["local_port"])
        if owner:
            # 佔著的常是別台的 ssh -R：看不出是哪台，附上它回的 User-Agent（Windows／Linux、HeadlessChrome）
            ua = svc["verify"].get("same_as_host") and local_json(f"http://127.0.0.1:{svc['local_port']}{path}").get("User-Agent")
            mine = [f"{s} {h}" for s, h in recorded() if (s, h) != (args.service, args.host)
                    and saved(s, h).get("local_port") == svc["local_port"]
                    and forward_alive(h, {"name": s})]
            die(f"這台的 {svc['local_port']} 被別的程式佔著（{owner}" + (f"；它回的 User-Agent：{printable(ua)}" if ua else "")
                + (f"；記錄裡是 up {mine[0]} 的轉發" if mine else "") + "）：請使用者處理，不自動換 port")
    running_there = state.get("listen") == "ours" or state.get("serve") == "ours"
    # keep_running 的服務（browser）在那台開著、這台還沒轉發是常態（使用者自己開的 Chrome），不用收掉重起
    if forwarded or (running_there and not (forward and svc["keep_running"])):
        ok = verify_service(args.host, svc, url, key_env)
        if ok:
            say(f"{args.service} 在 {args.host} 已經起好：{url}{path}")
            say_mcp(svc, url + path, key_env, args.host)
            set_recorded(args.service, args.host, True, svc, key_env)
            return
        if ok is None:
            cannot_compare(args, svc, key_env)
        say("上一輪起的沒通過驗證，收掉重起")
        stop(args.host, svc)
        if forward and svc["auto_port"] and args.local_port is None:
            # 記下的 port 可能是舊版留的、或已經給別台：重挑，不然會跳過 port_owner 的檢查
            svc["local_port"] = pick_port(args.service, args.host, svc["local_port"])
            url = f"http://127.0.0.1:{svc['local_port']}"
    # 那台已經在聽（使用者開著的 Chrome）：不叫 task，叫了會在他桌面多彈一個視窗
    already_listening = forward and svc["keep_running"] and state.get("listen") == "ours"
    if not keyed and not already_listening:
        if state.get("procs", "0") not in ("", "0") and state.get("listen") == "none":
            die(f"{args.host} 上命令列有 {svc['match']} 的程式開著，但沒在聽 {svc['port']}"
                f"（browser：chrome-agent profile 的 Chrome 開著但沒開 {svc['port']}）：請使用者先關掉它再 up")
        if state.get("task") != "1":
            die(f"{args.host} 還沒有 task {svc['task']['name']}：{args.service} 的 task 由服務的 skill 建（問過使用者），"
                "remote-access 不建")
    if keyed and state.get("task") != "1" and svc["task"]["keep"] and not args.create_task:
        die(f"{args.host} 還沒有常駐 task {svc['task']['name']}：它會一直留在那台，問過使用者後加 --create-task 再跑")

    say(f"{args.service} 在 {args.host} 已經開著，開 ssh 轉發…" if already_listening else
        f"在 {args.host} 起 {args.service}（task {svc['task']['name']}），" + ("開 ssh 轉發…" if forward else "開 tailscale serve…"))
    # forward 只有 ssh 轉進來的 127.0.0.1 連得到，不用 allowlist
    security = "''" if forward else (
        '"`n[security]`nip_allowlist = [' + ", ".join(f"'{ip}'" for ip in allow) + ']`n"')
    if keyed and not put_key(args.host, key):
        die(f"經 sftp 把 key 放到 {args.host} 失敗：確認 sftp {args.host} 連得上（那台 sshd 要開 sftp subsystem）")
    if keyed:
        code, out = win(args.host, ps_script("start", PS_START, svc, BIND="127.0.0.1" if forward else "0.0.0.0",
                                             SECURITY=security, SERVE="$false" if forward else "$true",
                                             # keep: false 的 task 每次 up 建、down 刪，不用問
                                             CREATE="$true" if args.create_task or not svc["task"]["keep"] else "$false"))
    elif already_listening:
        code, out = 0, {"started": "1"}
    else:
        code, out = win(args.host, ps_script("start", PS_RUN, svc))
    if code != 0 or out.get("started") != "1":
        reason = {
            "notask": "task 不在（加 --create-task 建）" if keyed else "task 不在（由服務的 skill 建，remote-access 不建）",
            "noexe": "那台找不到 windows-mcp（照 windows-access 裝）",
            "taskcreate": "建 task 失敗",
            "nolisten": f"server 30 秒內沒在 {svc['port']} 起來（桌面 session 有沒有登入著；其他原因看服務的 skill）",
            "serve": "tailscale serve 沒開起來",
        }.get(out.get("error"), f"exit {code}")
        stop(args.host, svc)
        die(f"起不來：{reason}。起了一半的已收掉")
    if forward:
        ok, err = forward_open(args.host, svc)
        if not ok:
            stop(args.host, svc)
            die(f"ssh 轉發開不起來（{err or '沒有錯誤訊息'}）。起了一半的已收掉")
    ok = verify_service(args.host, svc, url, key_env)
    if ok is None:
        cannot_compare(args, svc, key_env)
    if not ok:
        stop(args.host, svc)
        die("驗證沒過，起了一半的已收掉。看 remote-access 的 reference.md")
    via = f"（ssh 轉到 {args.host} 的 {svc['port']}）" if forward else ""
    say(f"網址：{url}{path}{via}")
    say_mcp(svc, url + path, key_env, args.host)
    set_recorded(args.service, args.host, True, svc, key_env)


def cannot_compare(args, svc, key_env):
    """比對不了（那台查不到值）：不是接錯，轉發留著、記下來，讓 ps／down 找得到。"""
    set_recorded(args.service, args.host, True, svc, key_env)
    die(f"轉發留著（http://127.0.0.1:{svc['local_port']}）：確認 ssh {args.host} 正常後重跑 up，"
        f"不用了就 down {args.service} {args.host}")


def cmd_down(args):
    svc = resolve(args)
    if svc["mode"] == "herdr":
        return cua().cmd_down(args)
    if args.dry_run and svc["keep_running"]:
        say(f"[dry-run] {args.host}：只關 ssh 轉發，{svc['match']}（聽 {svc['port']}）留在那台")
        return
    if args.dry_run:
        say(f"[dry-run] {args.host}：停 {svc['task']['name']} 和聽 {svc['port']} 的 {svc['match']}、"
            f"{'關 ssh 轉發' if svc['mode'] == 'ssh-forward' else '關 tailscale serve'}、"
            f"刪那台的設定檔，task {'留著' if svc['task']['keep'] else '刪掉'}")
        return
    was, clean = stop(args.host, svc)
    if not clean:
        die(f"{args.host} 還沒收乾淨：在那台看 {svc['port']} 誰在聽、tailscale serve status，重跑 down 也安全")
    set_recorded(args.service, args.host, False)
    say(f"{args.service} 在 {args.host} 已收乾淨" if was else f"{args.service} 在 {args.host} 本來就沒開")


def ps_verify(host, svc, base, key_env=None):
    if svc["mode"] == "herdr":
        return "在跑"  # ps 不進 pane 呼叫 tool，只看常駐程式在不在
    if "key" in svc:
        key_env = key_env or svc["key"]["env"]
        if not export_key(key_env):
            return f"沒驗證（auth.env 沒有 {key_env}）"
    with contextlib.redirect_stdout(io.StringIO()):  # verify 的過程訊息不混進表格
        ok = verify_service(host, svc, base, key_env)
    return "通過" if ok else "比對不了" if ok is None else "沒通過"


def ps_serve(svc, host):
    """tailscale-serve 模式：回 (驗證打的網址, 驗不了的原因)；HostName 不是 ts.net 回 None。"""
    hostname = ssh_hostname(host)
    if not hostname.endswith(".ts.net"):
        return None
    base = f"https://{hostname}"
    state = probe(host, svc)
    if not state or "timeout" in state:
        return base, "逾時" if state else "ssh 連不上"
    if "ours" not in (state.get("listen"), state.get("serve")):
        return base, "沒在跑"
    return base, ""


def ps_forward(svc, host):
    """ssh-forward 模式：網址是本機 port。轉發沒開（ssh -O check）時再問那台，在跑就列出來、說驗不了。"""
    base = f"http://127.0.0.1:{svc['local_port']}"
    if forward_alive(host, svc):
        return base, ""
    state = probe(host, svc)
    if not state or "timeout" in state:
        return base, "逾時" if state else "ssh 連不上"
    if state.get("listen") != "ours":
        return base, "沒在跑"
    return base, "在跑但轉發沒開"


def cua():
    """mode: herdr 的做法。那支 import 這支，所以用到才載入。"""
    import remote_access_cua
    return remote_access_cua


PS_BY_MODE = {"tailscale-serve": ps_serve, "ssh-forward": ps_forward, "herdr": lambda svc, host: cua().ps_state(host)}


def running(service=None, host=None):
    """查服務，回 [(服務, host, 整理好的服務定義, 驗證打的網址, 驗不了的原因)]。用查的，不動那台。

    給了 host 就直接查那台，沒在跑不列；沒給就查 up 記下來的（recorded），沒在跑、連不上也列。
    """
    # 包含空記錄的 ps 也先驗配置；ssh -G 可能觸發 Match exec，不能在驗證前執行。
    services = load_services()
    if host:
        pairs = [(name, host) for name in ([service] if service else services)]
    else:
        pairs = [p for p in recorded() if not service or p[0] == service]
    found, hosts, seen = [], ssh_hosts(), set()
    for name, h in pairs:
        if h not in hosts and not host:  # 指定的 host 打錯時交給 resolve 報「不認得」
            say(f"記錄裡的 {h} 不在 ssh config 了，略過：刪掉 {state_dir() / 'connected'} 的那一行")
            continue
        # `Host desktop henry-desktop` 是同一台：照 ssh -G 的 hostname 只查一次
        same = (name, ssh_hostname(h) or h)
        if same in seen:
            continue
        seen.add(same)
        # mode 看 resolve 之後的（含 hosts.<host> 覆寫）；resolve 可能 die，先在主執行緒做完
        found.append((name, h, resolve(SimpleNamespace(service=name, host=h))))
    # 多台同時查：一台卡住只拖到它自己的逾時，不疊加
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        hits = list(pool.map(lambda f: PS_BY_MODE[f[2]["mode"]](f[2], f[1]), found))
    return [(*f, *hit) for f, hit in zip(found, hits) if hit and not (host and hit[1] == "沒在跑")]


PS_HEADER = ("服務", "host", "mode", "網址或本機 port", "MCP", "驗證")


def ps_rows(service=None, host=None, key_env=None):
    """ps 的表格內容（不含標題），remote-access mcp 的 list_hosts 也用這份。"""
    rows = []
    for name, h, svc, base, note in running(service, host):
        url = base + svc["verify"].get("path", "/")
        rows.append((name, h, svc["mode"], url, svc_mcp(svc) or mcp_name(url) or "-",
                     f"{note}（重跑 up，不用了就 down）" if note else
                     # up 時用 --key-env 的機器照記下的變數驗
                     ps_verify(h, svc, base, key_env or saved(name, h).get("key_env"))))
    return rows


def table(rows):
    """對齊成一行一行的字串；中文字在終端機佔兩格。"""
    width = lambda c: sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in c)
    widths = [max(width(r[i]) for r in rows) for i in range(len(rows[0]))]
    return ["  ".join(c + " " * (w - width(c)) for c, w in zip(r, widths)).rstrip() for r in rows]


def cmd_ps(args):
    if args.key_env and not ENV_NAME_RE.fullmatch(args.key_env):
        die(f"--key-env 要是環境變數名稱：{args.key_env}")
    rows = ps_rows(args.service, args.host, args.key_env)
    if not rows:
        say("沒有在跑的服務" if args.host else "這台沒有 up 過的機器（只列 up 過的；查別台用 ps <服務> <host>）")
        return
    for line in table([PS_HEADER, *rows]):
        say(line)


def main(argv, prog):
    if "--local" in argv:
        from remote_access_cua_local import main as local_cua
        return local_cua(argv, prog)
    cmd = prog.split()[-1]
    parser = argparse.ArgumentParser(prog=prog, description=__doc__.split("\n\n")[0])
    try:
        reject_local_abbreviations(argv)
    except ValueError as error:
        parser.error(str(error))
    if cmd == "ps":
        parser.add_argument("--local", action="store_true", help="（Deprecated，改用 mise 任務 cua:up 與官方 cua-driver）cua --local：原生 Windows 以官方 CLI 管理自有服務；不提供 SSH host")
        parser.add_argument("service", nargs="?", help="只查這個服務（預設全部）")
        parser.add_argument("host", nargs="?", help="只查這台（預設 ssh config 的全部 host）")
        parser.add_argument("--key-env", help="驗證改用 auth.env 裡這個變數名的 key（同 up 的 --key-env；預設看 services.yaml 的 key.env）")
        args = parser.parse_args(argv)
        sys.stdout.reconfigure(line_buffering=True)
        return cmd_ps(args)
    parser.add_argument("--local", action="store_true", help="（Deprecated，改用 mise 任務 cua:up 與官方 cua-driver）cua --local：取代 SSH host；須 cua.local_windows:true 與非提權 active 登入 session")
    parser.add_argument("service", help="services.yaml 裡的服務名稱")
    parser.add_argument("host", help="ssh config 的 Host")
    parser.add_argument("--dry-run", action="store_true", help="只印要做什麼，不連那台")
    if cmd == "up":
        parser.add_argument("--create-task", action="store_true",
                            help="那台還沒有常駐 task 時建一個（會一直留著，先問使用者）")
        parser.add_argument("--key-env", help="改用 auth.env 裡這個變數名的 key（預設看 services.yaml 的 key.env）")
        parser.add_argument("--local-port", type=int,
                            help="ssh-forward 模式這次改轉到這台的這個 port（例如 browser 給 chrome-devtools MCP 用 9222）；被佔就報錯，不換")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(line_buffering=True)
    (cmd_up if cmd == "up" else cmd_down)(args)

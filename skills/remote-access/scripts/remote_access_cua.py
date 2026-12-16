r"""Cua Driver（mode: herdr）的 up、down、ps，和 call 子命令。

  remote-access call cua <host> <tool> ['<json>'] [--screenshot <檔案>]

Cua 沒有 port，一般權限的常駐程式又會拒絕 ssh 來的呼叫：OpenSSH 的 Administrators 登入是 elevated、session 0（trycua/cua#4957）。
那台的 herdr server 跑在登入的桌面、一般權限，所以用 ssh 叫 herdr 在 pane 裡跑 run.ps1，由它呼叫 Cua：

  這台 ─sftp→ <id>.in ─ssh→ herdr pane run → run.ps1 → cua-driver call → <id>.out/.err/.exit ─ssh（base64）→ 這台

打進 pane 的只有固定字串、亂數 id、驗過格式的 tool 名稱。JSON 只走檔案，不進任何指令列。
檔案都在那台的 ~\.remote-access-cua，down 刪掉。常駐程式是不是這支起的，看它的上層行程是不是自己那個 tab 的 shell。

tool 的 JSON 印在 stdout；失敗時訊息印在 stderr、exit 1。
"""
import argparse
import base64
import binascii
import contextlib
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from remote_access_common import say
from remote_access_service import die, recorded, resolve, set_recorded, win

LABEL = "remote-access-cua"
# 打進 herdr pane、Start-Process 的參數
TOOL_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")
# 加上 sftp 20 秒、ssh 多等的 30 秒仍在 Claude Code 的 Bash 預設 120 秒內，逾時的訊息才送得到
CALL_TIMEOUT = 60

# 配對 dotfiles 的 current.json；只在桌面 pane 執行，不掃版本、不裝程式。
DRIVER_LOCATOR = r"""
function Test-CuaDriverFile([string]$path) {
  try { [IO.Directory]::GetFiles((Split-Path $path)) | Out-Null }
  catch {
    $cause = $_.Exception.GetBaseException()
    if ($cause -is [IO.DirectoryNotFoundException]) { return $false }
    throw "Cannot inspect Driver directory (check desktop junction permissions; do not reinstall): $($cause.Message)"
  }
  return (Test-Path -LiteralPath $path -PathType Leaf -ErrorAction Stop)
}
function Get-CuaDriverArch {
  $arch = $env:PROCESSOR_ARCHITEW6432
  if (-not $arch) { $arch = $env:PROCESSOR_ARCHITECTURE }
  switch ($arch) {
    'AMD64' { return 'x86_64' }
    'ARM64' { return 'arm64' }
    default { throw "Unsupported Windows architecture: $arch" }
  }
}
function Read-CuaDriverVersion([string]$exe) {
  $ErrorActionPreference = 'Stop'
  $global:LASTEXITCODE = 0
  $output = @(& $exe --version 2>&1)
  $text = ($output -join "`n").Trim()
  if ($LASTEXITCODE -ne 0 -or $text -notmatch '(?<![0-9.])[0-9]+\.[0-9]+\.[0-9]+(?![0-9.])') {
    throw "Driver executable version check failed: $exe"
  }
  return $text
}
function Resolve-CuaDriver {
  $official = Join-Path $env:LOCALAPPDATA 'Programs\Cua\cua-driver\bin\cua-driver.exe'
  if (Test-CuaDriverFile $official) {
    $null = Read-CuaDriverVersion $official
    return $official
  }
  $root = Join-Path $env:LOCALAPPDATA 'Programs\Cua\dotfiles-driver'
  $pointer = Join-Path $root 'current.json'
  if (-not (Test-Path -LiteralPath $pointer -PathType Leaf -ErrorAction Stop)) {
    throw 'Missing Cua Driver and dotfiles current.json; remote-access does not install Driver'
  }
  $raw = Get-Content -LiteralPath $pointer -Raw -ErrorAction Stop
  if ($raw -cnotmatch '\A[ \t\r\n]*\{') { throw 'Invalid Cua Driver current.json: root must be an object' }
  $selected = $raw | ConvertFrom-Json -ErrorAction Stop
  $names = @($selected.PSObject.Properties.Name)
  if ($selected -is [array] -or $names.Count -ne 2 -or $names -cnotcontains 'version' -or $names -cnotcontains 'arch' -or
      $selected.version -isnot [string] -or $selected.version -cnotmatch '\A[0-9]+\.[0-9]+\.[0-9]+\z' -or
      $selected.arch -isnot [string] -or @('x86_64', 'arm64') -cnotcontains $selected.arch) {
    throw 'Invalid Cua Driver current.json: only numeric version (x.y.z) and arch (x86_64/arm64) are accepted'
  }
  if ($selected.arch -cne (Get-CuaDriverArch)) { throw 'Cua Driver current.json architecture mismatch' }
  $exe = Join-Path $root "releases\$($selected.version)-windows-$($selected.arch)\cua-driver.exe"
  if (-not (Test-CuaDriverFile $exe)) { throw 'Selected Cua Driver executable is missing' }
  $actual = Read-CuaDriverVersion $exe
  if ($actual -notmatch ('(?<![0-9.])' + [regex]::Escape($selected.version) + '(?![0-9.])')) {
    throw "Selected Cua Driver version mismatch: $actual"
  }
  return $exe
}
"""

# 在 pane 裡（一般權限、桌面 session）跑的腳本，只能有 ASCII。
# 官方 bin 使用 junction；driver 的存在檢查也放這裡，避免 elevated SSH 誤判為缺檔。
# 用 Start-Process 直接把檔案接到 stdin／stdout：內容不經 PowerShell 的編碼轉換
RUNNER = r"""param([string]$Mode, [string]$Id, [string]$Tool, [switch]$Shot)
Set-Location -LiteralPath $PSScriptRoot
""" + DRIVER_LOCATOR + r"""
if ($Mode -eq 'serve') {
  $me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
  if ($me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { Set-Content elevated 1; 'elevated: refuse to run Cua'; exit 1 }
  try { $cua = Resolve-CuaDriver }
  catch { [IO.File]::WriteAllText((Join-Path $PSScriptRoot 'driver-error'), $_.Exception.Message); 'driver error'; exit 1 }
  & $cua serve
  exit
}
# no input file: the caller timed out and gave up, do not run it late
try { Move-Item "$Id.in" "$Id.run" -ErrorAction Stop } catch { 'expired'; exit 1 }
$code = 1
try {
  $cua = Resolve-CuaDriver
  $a = @('call', $Tool)
  if ($Shot) { $a += '--screenshot-out-file', "$Id.png" }
  $p = Start-Process -FilePath $cua -ArgumentList $a -WorkingDirectory $PSScriptRoot -NoNewWindow -PassThru -ErrorAction Stop `
    -RedirectStandardInput "$Id.run" -RedirectStandardOutput "$Id.out" -RedirectStandardError "$Id.err"
  $null = $p.Handle
  $p.WaitForExit()
  $code = $p.ExitCode
} catch { [IO.File]::WriteAllText("$PSScriptRoot\$Id.err", "$_") }
[IO.File]::WriteAllText("$PSScriptRoot\$Id.tmp", "$code")
Move-Item "$Id.tmp" "$Id.exit"
"$Tool exit=$code"
"""

PRELUDE = r"""
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$Label = '@LABEL@'
$Dir = Join-Path $HOME '.remote-access-cua'
$Run = 'powershell -NoProfile -ExecutionPolicy Bypass -File .remote-access-cua\run.ps1'
if (-not (Get-Command herdr -ErrorAction SilentlyContinue)) { 'error=noherdr'; exit 1 }
$Srv = @(Get-CimInstance Win32_Process -Filter "Name='herdr.exe'" | Where-Object { $_.CommandLine -match '\sserver\s*$' })
if (-not $Srv.Count) { 'error=noserver'; exit 1 }
if (@($Srv | Where-Object { $_.SessionId -eq 0 }).Count) { 'error=session0'; exit 1 }
# 這裡的輸出會被呼叫端接走，錯誤直接寫到 stdout
function Api {
  $r = (& herdr @args 2>$null | Out-String)
  if ($LASTEXITCODE -ne 0 -or -not $r.Trim()) { [Console]::Out.WriteLine('error=herdr'); exit 1 }
  ($r | ConvertFrom-Json).result
}
# Ws、DaemonTab、DaemonPane、CallPane
function Find {
  $script:Ws = @((Api workspace list).workspaces | Where-Object { $_.label -eq $Label })[0].workspace_id
  $script:DaemonTab = $script:DaemonPane = $script:CallPane = $null
  if (-not $Ws) { return }
  $script:DaemonTab = @((Api tab list --workspace $Ws).tabs | Where-Object { $_.label -eq 'cua-daemon' })[0].tab_id
  $panes = @((Api pane list --workspace $Ws).panes)
  $script:DaemonPane = @($panes | Where-Object { $_.tab_id -eq $DaemonTab })[0].pane_id
  $script:CallPane = @($panes | Where-Object { $_.tab_id -ne $DaemonTab })[0].pane_id
}
function Daemons { @(Get-CimInstance Win32_Process -Filter "Name='cua-driver.exe'" | Where-Object { $_.CommandLine -match '\sserve(\s|$)' }) }
# @(Mine)：上層行程是 DaemonPane 的 shell 的才是這支起的。shell 要比它早開：排除 shell 剛好用到別人已結束的上層行程的 pid
function Mine {
  if (-not $DaemonPane) { return }
  $shell = (Api pane process-info --pane $DaemonPane).process_info.shell_pid
  if (-not $shell) { return }
  $up = @{}; Get-CimInstance Win32_Process | ForEach-Object { $up[[int]$_.ProcessId] = [int]$_.ParentProcessId }
  Daemons | Where-Object { $i = [int]$_.ProcessId; for ($n = 0; $n -lt 5 -and $i -and $i -ne $shell; $n++) { $i = $up[$i] }; $i -eq $shell -and $_.CreationDate -gt (Get-Process -Id $shell).StartTime }
}
"""

UP = r"""
Find
if ($Ws -and -not $CallPane) { $null = Api tab create --workspace $Ws --cwd $HOME --no-focus; Find }
if (-not $Ws) { $null = Api workspace create --label $Label --cwd $HOME --no-focus; Find }
if (@(Mine).Count) { 'daemon=running'; exit 0 }
if (@(Daemons).Count) { 'daemon=foreign'; exit 0 }
if (-not $DaemonPane) { $null = Api tab create --workspace $Ws --label cua-daemon --cwd $HOME --no-focus; Find }
Remove-Item -LiteralPath "$Dir\elevated", "$Dir\driver-error" -ErrorAction SilentlyContinue
& herdr pane run $DaemonPane "$Run serve" *> $null
for ($i = 0; $i -lt 30; $i++) {
  if (Test-Path -LiteralPath "$Dir\elevated") { 'error=elevated'; exit 1 }
  if (Test-Path -LiteralPath "$Dir\driver-error") {
    'error=' + ([IO.File]::ReadAllText("$Dir\driver-error") -replace '[\r\n]+', ' ')
    exit 1
  }
  if (@(Mine).Count -and @([IO.Directory]::GetFiles('\\.\pipe\') -match '\\cua-driver$').Count) { 'daemon=started'; exit 0 }
  Start-Sleep -Seconds 1
}
'error=nodaemon'; exit 1
"""

CALL = r"""
$f = "$Dir\@ID@"
try {
  Find
  if (-not $CallPane) { 'error=notup'; exit 1 }
  & herdr pane run $CallPane "$Run call @ID@ @TOOL@@SHOT@" *> $null
  $end = (Get-Date).AddSeconds(@TIMEOUT@)
  while (-not (Test-Path -LiteralPath "$f.exit") -and (Get-Date) -lt $end) { Start-Sleep -Milliseconds 200 }
  if (-not (Test-Path -LiteralPath "$f.exit")) {
    # 刪得掉 .in 就是還沒開始，之後也跑不起來（run.ps1 要先搬走它）
    try { Remove-Item -LiteralPath "$f.in" -ErrorAction Stop; 'error=notrun' } catch { 'error=slow' }
    exit 1
  }
  foreach ($k in 'out', 'err', 'png') {
    if (Test-Path -LiteralPath "$f.$k") { [Console]::Out.WriteLine("$k=" + [Convert]::ToBase64String([IO.File]::ReadAllBytes("$f.$k"))) }
  }
  'code=' + [IO.File]::ReadAllText("$f.exit")
} finally { Remove-Item "$f.*" -Force -ErrorAction SilentlyContinue }
"""

DOWN = r"""
Find
$was = [int][bool]$Ws
$mine = @(Mine | ForEach-Object { $_.ProcessId })
if ($mine.Count) {
  & herdr pane send-keys $DaemonPane ctrl+c *> $null
  for ($i = 0; $i -lt 10 -and @(Mine).Count; $i++) { Start-Sleep -Seconds 1 }
  Mine | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}
if ($Ws) { $null = Api workspace close $Ws }
for ($i = 0; $i -lt 10 -and (Test-Path -LiteralPath $Dir); $i++) { Remove-Item -LiteralPath $Dir -Recurse -Force -ErrorAction SilentlyContinue; if ($i) { Start-Sleep -Milliseconds 500 } }
Find
$left = @(Daemons | Where-Object { $mine -contains $_.ProcessId }).Count
"others=$(@(Daemons).Count)"
"was_running=$was"
"clean=$([int](-not $Ws -and -not $left -and -not (Test-Path -LiteralPath $Dir)))"
"""

PROBE = r"""
Find
"state=$(if (-not $Ws) { 'none' } elseif (@(Mine).Count) { 'mine' } elseif (@(Daemons).Count) { 'foreign' } else { 'dead' })"
"""

ERRORS = {
    "noherdr": "那台找不到 herdr（照 dotfiles 裝）",
    "noserver": "那台沒有 herdr server 在跑：請使用者登入桌面、開 herdr",
    "session0": "那台的 herdr server 在 session 0，碰不到桌面：照 herdr-workflow 的 server.md 換回登入的 session",
    "herdr": "那台的 herdr 指令失敗：在那台跑 herdr workspace list 看訊息",
    "nocua": "那台沒裝 Cua Driver（remote-access 不裝，問使用者）",
    "elevated": "那台的 herdr pane 是系統管理員權限，不用它跑 Cua：照 herdr-workflow 的 server.md 換回一般權限",
    "nodaemon": "Cua 的常駐程式 30 秒內沒起來",
    "notup": f"workspace {LABEL} 不在了：重跑 up",
    "notrun": f"{CALL_TIMEOUT} 秒內 pane 沒有開始跑，這次呼叫已取消：在那台 herdr 看 {LABEL} 的 pane 是不是卡住",
    "slow": f"{CALL_TIMEOUT} 秒內沒跑完，可能已經執行了一部分：先重讀畫面，不要直接重送",
    "timeout": "ssh 逾時",
}
UNKNOWN = "不知道有沒有執行：先重讀畫面，不要直接重送"


def send(host, action, body, timeout=90, **values):
    """在那台（ssh 那邊）跑一段；回 {key: value}，失敗時有 error。"""
    # 去掉整行註解和縮排：編碼後的指令不能超過 cmd.exe 的 8191 字元
    script = f"# remote-access:cua-{action}\n" + re.sub(r"(?m)^ *(#.*\n)?", "", PRELUDE + body)
    for k, v in {"LABEL": LABEL, **values}.items():
        script = script.replace(f"@{k}@", v)
    code, out = win(host, script, timeout=timeout)
    if "timeout" in out:
        out["error"] = "timeout"
    elif code != 0 or not out:
        out.setdefault("error", f"ssh {host} 跑 PowerShell 失敗（exit {code}）：先確認 ssh {host} 連得上、那台是 Windows")
    return out


def reason(error):
    return ERRORS.get(error, error)


def put(host, name, text):
    """經 sftp 放到那台的 ~/.remote-access-cua/<name>。同 put_key，不走 PowerShell 的 stdin。"""
    with tempfile.TemporaryDirectory() as d:
        local = Path(d) / "file"
        local.write_text(text, encoding="ascii")
        try:
            p = subprocess.run(
                ["sftp", "-q", "-b", "-", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host],
                input=f'-mkdir .remote-access-cua\nput "{local}" .remote-access-cua/{name}\n',
                capture_output=True, text=True, errors="replace", timeout=20,
            )
        except subprocess.TimeoutExpired:
            return False
    return p.returncode == 0


def call(host, tool, params, shot=False):
    """呼叫一個 tool，回 (錯誤訊息, stdout bytes, 截圖 bytes)；成功時錯誤訊息是空字串。"""
    call_id = secrets.token_hex(8)
    # ensure_ascii：中文寫成 \uXXXX，到那台不受編碼影響
    if not put(host, f"{call_id}.in", json.dumps(params)):
        return f"經 sftp 把參數放到 {host} 失敗：確認 sftp {host} 連得上", b"", b""
    out = send(host, "call", CALL, timeout=CALL_TIMEOUT + 30,
               ID=call_id, TOOL=tool, SHOT=" -Shot" if shot else "", TIMEOUT=str(CALL_TIMEOUT))
    if "error" in out:
        error = out["error"]
        # 那台自己回報的錯誤才知道有沒有執行；ssh 斷線、逾時時 tool 可能已經跑了
        return reason(error) if error in ERRORS and error != "timeout" else f"{reason(error)}。{UNKNOWN}", b"", b""
    try:
        stdout, stderr, png = (base64.b64decode(out.get(k, ""), validate=True) for k in ("out", "err", "png"))
        code = out["code"]
    except (binascii.Error, KeyError):
        return f"那台回的內容不完整，{UNKNOWN}", b"", b""
    if code != "0":
        # Cua 的錯誤有時在 stdout、有時在 stderr
        text = b"\n".join(s.strip() for s in (stdout, stderr) if s.strip()).decode("utf-8", "replace")
        return text or f"cua-driver exit {code}，沒有訊息", b"", b""
    return "", stdout, png


def cmd_up(args):
    if args.create_task or args.key_env or args.local_port is not None:
        die(f"{args.service} 沒有 task、key、port：不能用 --create-task、--key-env、--local-port")
    if args.dry_run:
        say(f"[dry-run] {args.host}：開 herdr workspace {LABEL}，在裡面跑 cua-driver serve（已經有人起就用那個）")
        return
    before = send(args.host, "probe", PROBE)
    if "error" in before:
        die(f"起不來：{reason(before['error'])}")

    def fail(why):
        # 這次才開的 workspace 收掉；本來就在的留著，別的呼叫可能正在用
        if before.get("state") == "none":
            clean = send(args.host, "down", DOWN).get("clean") == "1"
            why += "。起了一半的已收掉" if clean else f"。沒收乾淨，跑 down {args.service} {args.host}"
        die(why)

    if not put(args.host, "run.ps1", RUNNER):
        fail(f"經 sftp 放腳本到 {args.host} 失敗：確認 sftp {args.host} 連得上")
    out = send(args.host, "up", UP)
    if "error" in out:
        fail(f"起不來：{reason(out['error'])}")
    error, _, _ = call(args.host, "list_windows", {})
    if error:
        fail(f"常駐程式在，但呼叫 list_windows 失敗：{error}")
    set_recorded(args.service, args.host, True)
    say(f"{args.service} 在 {args.host} " + ("已經起好" if out.get("daemon") == "running" else "起好了")
        + f"：那台 herdr 的 workspace {LABEL}，list_windows 通過")
    if out.get("daemon") == "foreign":
        say("常駐程式本來就在跑，不是這支起的：借用它，down 不會停它")
    say(f"呼叫：remote-access call {args.service} {args.host} <tool> '<json>'")


def cmd_down(args):
    if args.dry_run:
        say(f"[dry-run] {args.host}：停自己起的 cua-driver、關 herdr workspace {LABEL}、刪 ~\\.remote-access-cua")
        return
    out = send(args.host, "down", DOWN)
    if out.get("clean") != "1":
        die(f"{args.host} 還沒收乾淨：{reason(out.get('error', f'workspace {LABEL}、自己起的 cua-driver 或 ~/.remote-access-cua 還在'))}。重跑 down 也安全")
    set_recorded(args.service, args.host, False)
    say(f"{args.service} 在 {args.host} " + ("已收乾淨" if out.get("was_running") == "1" else "本來就沒開"))
    if out.get("others", "0") != "0":
        say("那台還有別人起的 cua-driver，沒有動它")


def ps_state(host):
    """給 ps 的一列：回 (位置, 不能用的原因)。"""
    out = send(host, "probe", PROBE, timeout=float(os.environ.get("REMOTE_ACCESS_PROBE_TIMEOUT", "15")))
    where = f"herdr:{LABEL}"
    if "error" in out:
        error = out["error"]
        return where, "逾時" if error == "timeout" else reason(error) if error in ERRORS else "ssh 連不上"
    return where, "" if out.get("state") in ("mine", "foreign") else "沒在跑"


def main(argv, prog):
    parser = argparse.ArgumentParser(prog=prog, description="在那台呼叫一個 Cua tool，JSON 印在 stdout；失敗時訊息在 stderr、exit 1。")
    parser.add_argument("service", help="services.yaml 裡 mode 是 herdr 的服務（現在只有 cua）")
    parser.add_argument("host", help="ssh config 的 Host，要先 up")
    parser.add_argument("tool", help="Cua 的 tool 名稱，例如 list_windows、get_window_state、click")
    parser.add_argument("json", nargs="?", default="{}", help="參數，一個 JSON object（預設 {}）")
    parser.add_argument("--screenshot", metavar="檔案", help="把這個 tool 回的截圖存到這台的檔案（PNG）")
    args = parser.parse_args(argv)
    with contextlib.redirect_stdout(sys.stderr):  # stdout 只放 tool 的 JSON
        svc = resolve(SimpleNamespace(service=args.service, host=args.host))
    if svc["mode"] != "herdr":
        sys.exit(f"{args.service} 不能用 call：只有 mode 是 herdr 的服務（cua）")
    if (args.service, args.host) not in recorded():
        sys.exit(f"還沒 up：先跑 remote-access up {args.service} {args.host}")
    if not TOOL_RE.fullmatch(args.tool):
        sys.exit(f"tool 名稱只能英數和 _：{args.tool}")
    try:
        params = json.loads(args.json)
    except ValueError as e:
        sys.exit(f"參數不是 JSON：{e}")
    if not isinstance(params, dict):
        sys.exit("參數要是 JSON object，例如 '{\"pid\": 123}'")
    # 先看存不存得了：tool 跑完才發現的話，重跑會再做一次動作
    shot = Path(args.screenshot or "x.png")
    if shot.is_dir() or not shot.parent.is_dir():
        sys.exit(f"--screenshot 存不了：{shot} 要是檔案，資料夾要先存在")
    error, stdout, png = call(args.host, args.tool, params, bool(args.screenshot))
    if error:
        sys.exit(error)
    sys.stdout.buffer.write(stdout)
    sys.stdout.flush()
    if args.screenshot:
        if not png:
            sys.exit(f"{args.tool} 沒有回截圖，沒寫 {args.screenshot}")
        shot.write_bytes(png)

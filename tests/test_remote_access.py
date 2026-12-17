"""remote-access 的 funnel 與 quick-tunnel 子命令：開、公網驗證、收。

tailscale、cloudflared、curl、sudo 都換成 PATH 上的假指令（見 FAKE_*），不會真的開公開網址或連外。
假 tailscale 用檔案代表「Funnel 開著」：前景的 `funnel --https=N <target>` 在跑時 fg-funnel-N 在，
被收掉（SIGTERM）後消失；`--bg` 留下的設定是 bg-funnel-N，`funnel --https=N off` 才會消失。
假 cloudflared 同理（cloudflared-running）。
假 curl 打公開網址：有東西開著時帶了正確 header 回 200、否則 401；沒開時 Funnel 回 000、quick tunnel 回 530。
假 powershell.exe 模擬從 WSL 叫 Windows 的程式：它開的 tailscale／cloudflared 在 powershell.exe 被停掉後還在跑。
"""
import json
import os
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RA_SCRIPTS = ROOT / "skills" / "remote-access" / "scripts"
ENTRY = RA_SCRIPTS / "remote-access"
FUNNEL = [sys.executable, str(ENTRY), "funnel"]
QUICK = [sys.executable, str(ENTRY), "quick-tunnel"]
# 舊名 alias（dotfiles 換完由 agent-config#124 收）：直接執行，不經 python

HOST = "box.tail123.ts.net"
QUICK_HOST = "quiet-fox-123.trycloudflare.com"
PUBLIC_IP = "203.0.113.7"
KEY = "s3cret-key"

# ==========================================================================
# 假指令
# ==========================================================================

FAKE_TAILSCALE = r"""#!/usr/bin/env bash
state="$FAKE_STATE"
echo "tailscale $*" >> "$state/calls"
case "$1 $2" in
  "status --json") echo '{"Self":{"DNSName":"__HOST__."}}' ;;
  "debug prefs") echo "{\"OperatorUser\":\"${FAKE_OPERATOR:-$USER}\"}" ;;
  "funnel status")
    # FAKE_STATUS_HIDES_FG=1：前景 Funnel 不列成 serve config（2026-11-05 henry-laptop 的 Windows tailscale 就是這樣）
    listed=0 hidden=0
    for f in "$state"/bg-funnel-* "$state"/fg-funnel-*; do
      [ -e "$f" ] || continue
      case "$f" in */fg-funnel-*) [ -n "$FAKE_STATUS_HIDES_FG" ] && { hidden=1; continue; } ;; esac
      listed=1
      p=${f##*-funnel-}
      echo "# Funnel on:"
      echo "https://__HOST__:$p (Funnel on)"
      echo "|-- / proxy $(cat "$f")"
    done
    if [ "$listed" = 0 ]; then [ "$hidden" = 1 ] && echo "# Funnel on:"; echo "No serve config"; fi
    ;;
  funnel\ --https=*)
    port=${2#--https=}
    if [ "$3" = off ]; then rm -f "$state/bg-funnel-$port"; exit 0; fi
    echo "$3" > "$state/fg-funnel-$port"
    trap 'rm -f "$state/fg-funnel-$port"; exit 0' TERM INT
    while :; do sleep 0.1; done
    ;;
esac
"""

FAKE_CURL = r"""#!/usr/bin/env bash
state="$FAKE_STATE"
printf 'curl' >> "$state/calls"; printf ' %q' "$@" >> "$state/calls"; echo >> "$state/calls"
case "$*" in *dns-query*)
  # FAKE_DNS_MISSES=N：前 N 次查詢還沒有紀錄（Funnel 剛開時公開 DNS 還查不到）
  n=$(cat "$state/dns-count" 2>/dev/null || echo 0); echo $((n + 1)) > "$state/dns-count"
  if [ "$n" -lt "${FAKE_DNS_MISSES:-0}" ]; then echo '{"Status":3}'; exit 0; fi
  echo '{"Answer":[{"type":5,"data":"x."},{"type":1,"data":"__IP__"}]}'; exit 0 ;; esac
header="" all="$*"
while [ $# -gt 0 ]; do
  if [ "$1" = -H ] && [ "${2:0:1}" = @ ]; then header=$(cat "${2:1}"); fi
  shift
done
if [ -n "$FAKE_CURL_DOWN" ]; then printf 000; exit 7; fi
# 公開網址有沒有東西在接：remote-up 代表別台開著
case "$all" in
  *__QUICK_HOST__*) [ -e "$state/cloudflared-running" ] || [ -e "$state/remote-up" ] || { printf 530; exit 0; } ;;
  *) compgen -G "$state/*-funnel-*" >/dev/null || [ -e "$state/remote-up" ] || { printf 000; exit 7; } ;;
esac
if [ "$header" = "Authorization: Bearer __KEY__" ]; then printf 200; else printf 401; fi
"""

# 跟真的 cloudflared 一樣把網址印在 stderr；在跑時 cloudflared-running 檔案在，SIGTERM 後消失
FAKE_CLOUDFLARED = r"""#!/usr/bin/env bash
state="$FAKE_STATE"
echo "cloudflared $*" >> "$state/calls"
if [ -n "$FAKE_CF_FAIL" ]; then echo "ERR failed to request quick Tunnel" >&2; exit 1; fi
touch "$state/cloudflared-running"
trap 'rm -f "$state/cloudflared-running"; exit 0' TERM INT
echo "INF Requesting new quick Tunnel on trycloudflare.com..." >&2
echo "INF |  https://__QUICK_HOST__  |" >&2
while :; do sleep 0.1; done
""".replace("__QUICK_HOST__", QUICK_HOST)

FAKE_TAILSCALE = FAKE_TAILSCALE.replace("__HOST__", HOST)
FAKE_CURL = FAKE_CURL.replace("__IP__", PUBLIC_IP).replace("__KEY__", KEY).replace("__QUICK_HOST__", QUICK_HOST)

# 從 WSL 叫 Windows 程式（TAILSCALE='powershell.exe -NoProfile -Command tailscale'、
# CLOUDFLARED='powershell.exe -NoProfile -Command cloudflared'）：開出來的 tailscale.exe／cloudflared.exe
# 自己一個 session，powershell.exe 被停掉它還在（2026-11-05 henry-laptop 實測）。
# 腳本用 Get-CimInstance … | Stop-Process 停、用 @(…).Count 數，這裡只認這兩種。
FAKE_WIN_POWERSHELL = r"""#!/usr/bin/env bash
state="$FAKE_STATE"
shift 2  # -NoProfile -Command
echo "powershell $*" >> "$state/calls"
name=$(printf '%s' "$*" | grep -oP "Name='\K[a-z]+" | head -1)
case "$*" in
  *Stop-Process*)
    pid=$(cat "$state/win-$name.pid" 2>/dev/null) || exit 0
    kill "$pid" 2>/dev/null
    while kill -0 "$pid" 2>/dev/null; do sleep 0.05; done
    rm -f "$state/win-$name.pid" ;;
  *.Count*)
    pid=$(cat "$state/win-$name.pid" 2>/dev/null)
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then echo 1; else echo 0; fi ;;
  "tailscale funnel --https="*" off"|"tailscale funnel status"*|"tailscale status"*|"tailscale debug"*)
    exec "$@" ;;
  tailscale\ *|cloudflared\ *)
    # 換個檔名跑：Windows 的行程在 WSL 用 pgrep 看不到，腳本只能從 PowerShell 停
    cp "$(command -v "$1")" "$state/$1.winbin"
    prog=$1; shift
    setsid "$state/$prog.winbin" "$@" </dev/null &
    set -- "$prog"
    echo $! > "$state/win-$1.pid"
    while :; do sleep 0.1; done ;;
esac
"""

FAKE_SUDO = r"""#!/usr/bin/env bash
echo "sudo $*" >> "$FAKE_STATE/calls"
exec "$@"
"""


class FakeBinTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name) / "state"
        self.bin = Path(self.tmp.name) / "bin"
        self.state.mkdir()
        self.bin.mkdir()
        for name, body in (("tailscale", FAKE_TAILSCALE), ("curl", FAKE_CURL), ("sudo", FAKE_SUDO),
                           ("cloudflared", FAKE_CLOUDFLARED)):
            path = self.bin / name
            path.write_text(body)
            path.chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "FAKE_STATE": str(self.state),
            "EXPOSE_PORT_PROBE_INTERVAL": "0",
        }
        self.env.pop("TAILSCALE", None)
        self.header_cmd = f"echo 'Authorization: Bearer {KEY}'"

    def calls(self):
        path = self.state / "calls"
        return path.read_text() if path.exists() else ""

    def funnel_open(self, port=8443):
        return any((self.state / f"{kind}-funnel-{port}").exists() for kind in ("fg", "bg"))

    def use_windows(self, var, prog):
        """把 var 設成經假 powershell.exe 叫 Windows 的 prog；測完收掉它留下的程式。"""
        ps = self.bin / "powershell.exe"
        ps.write_text(FAKE_WIN_POWERSHELL)
        ps.chmod(0o755)
        self.env[var] = f"{ps} -NoProfile -Command {prog}"
        self.addCleanup(self.kill_windows, prog)

    def kill_windows(self, prog):
        pid_file = self.state / f"win-{prog}.pid"
        if pid_file.exists():
            try:
                os.kill(int(pid_file.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass

    def open_args(self, *extra, header_cmd=None):
        return [
            *FUNNEL, "open", "--port", "8000", "--https", "8443",
            "--path", "/mcp", "--expect-without", "401", "--expect-with", "200",
            "--auth-header-cmd", header_cmd or self.header_cmd, *extra,
            "--", "-X", "POST", "-d", "{}",
        ]

    def start(self, args):
        proc = subprocess.Popen(
            args, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            start_new_session=True,
        )
        # 測試失敗時連假 tailscale 一起收，不留孤兒
        self.addCleanup(self.kill_group, proc)
        return proc

    def kill_group(self, proc):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
        proc.stdout.close()

    def read_until(self, proc, needle, timeout=15):
        # 直接讀 fd：TextIOWrapper 的 readline 會把後面幾行吞進自己的緩衝，select 就看不到了
        data = b""
        deadline = time.monotonic() + timeout
        while needle.encode() not in data:
            if time.monotonic() > deadline:
                self.fail(f"等不到 {needle!r}，目前輸出：\n{data.decode()}")
            ready, _, _ = select.select([proc.stdout], [], [], 0.2)
            if ready:
                chunk = os.read(proc.stdout.fileno(), 4096)
                if not chunk:
                    self.fail(f"程式結束了還沒印 {needle!r}：\n{data.decode()}")
                data += chunk
        return data.decode()


class FunnelTest(FakeBinTest):
    # ======================================================================
    # open：開、驗證、停著；收到 SIGTERM 就撤掉
    # ======================================================================

    def test_open_verifies_from_public_ip_then_closes_on_sigterm(self):
        proc = self.start(self.open_args())
        out = self.read_until(proc, "公開網址")
        self.assertIn(f"https://{HOST}:8443/mcp", out)
        self.assertIn("不帶驗證=401（要 401）", out)
        self.assertIn("帶驗證=200（要 200）", out)
        self.assertTrue(self.funnel_open())
        # 前景 Funnel，不寫持久設定
        self.assertNotIn("--bg", self.calls())
        self.assertIn("tailscale funnel --https=8443 http://127.0.0.1:8000", self.calls())
        # 從公開 DNS 查到的 IP 打，不是本機解析的 tailnet IP
        self.assertIn(f"--resolve {HOST}:8443:{PUBLIC_IP}", self.calls())

        proc.send_signal(signal.SIGTERM)
        rest, _ = proc.communicate(timeout=15)
        self.assertEqual(proc.returncode, 0, out + rest)
        self.assertFalse(self.funnel_open())
        self.assertIn("Funnel :8443 已收乾淨", rest)

    def test_auth_header_stays_out_of_curl_argv(self):
        proc = self.start(self.open_args())
        self.read_until(proc, "公開網址")
        proc.send_signal(signal.SIGTERM)
        proc.communicate(timeout=15)
        self.assertNotIn(KEY, self.calls())

    def test_open_fails_and_closes_when_verification_fails(self):
        proc = self.start(self.open_args(header_cmd="echo 'Authorization: Bearer wrong'"))
        out, _ = proc.communicate(timeout=15)
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn("公開網址", out)
        self.assertIn("帶驗證=401（要 200）", out)
        self.assertFalse(self.funnel_open())

    def test_open_fails_when_public_url_never_answers(self):
        self.env["FAKE_CURL_DOWN"] = "1"
        proc = self.start(self.open_args())
        out, _ = proc.communicate(timeout=30)
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn("公開網址", out)
        self.assertFalse(self.funnel_open())

    def test_open_waits_until_public_dns_has_the_name(self):
        self.env["FAKE_DNS_MISSES"] = "3"
        proc = self.start(self.open_args())
        out = self.read_until(proc, "公開網址")
        self.assertIn("不帶驗證=401（要 401）", out)
        # 等 DNS 時先說一聲，不然看起來像卡住（#157）
        self.assertIn(f"公開 DNS 還查不到 {HOST}", out)
        self.assertIn(f"--resolve {HOST}:8443:{PUBLIC_IP}", self.calls())
        proc.send_signal(signal.SIGTERM)
        proc.communicate(timeout=15)
        self.assertFalse(self.funnel_open())

    def test_open_fails_and_closes_when_public_dns_never_has_the_name(self):
        self.env["FAKE_DNS_MISSES"] = "999"
        proc = self.start(self.open_args())
        out, _ = proc.communicate(timeout=30)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("公開 DNS 一直查不到", out)
        self.assertNotIn("公開網址", out)
        self.assertFalse(self.funnel_open())

    def test_open_refuses_when_that_funnel_port_is_taken(self):
        (self.state / "bg-funnel-8443").write_text("http://127.0.0.1:3000")
        proc = self.start(self.open_args())
        out, _ = proc.communicate(timeout=15)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("8443", out)
        self.assertNotIn("funnel --https=8443 http", self.calls())
        # 別人的 Funnel 不能被收掉
        self.assertEqual((self.state / "bg-funnel-8443").read_text(), "http://127.0.0.1:3000")

    def test_open_rejects_ports_funnel_cannot_listen_on(self):
        args = self.open_args()
        args[args.index("8443")] = "9000"
        proc = self.start(args)
        out, _ = proc.communicate(timeout=15)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("443、8443、10000", out)
        self.assertNotIn("funnel --https", self.calls())

    def test_uses_sudo_when_user_is_not_tailscale_operator(self):
        self.env["FAKE_OPERATOR"] = "someone-else"
        proc = self.start(self.open_args())
        self.read_until(proc, "公開網址")
        proc.send_signal(signal.SIGTERM)
        proc.communicate(timeout=15)
        self.assertIn("sudo tailscale funnel --https=8443 http://127.0.0.1:8000", self.calls())

    def test_tailscale_command_can_be_overridden(self):
        # 從 WSL 叫 Windows 的 tailscale 就靠這個
        wrapper = self.bin / "win-tailscale"
        wrapper.write_text('#!/usr/bin/env bash\necho "wrapper" >> "$FAKE_STATE/calls"\nexec tailscale "$@"\n')
        wrapper.chmod(0o755)
        self.env["TAILSCALE"] = f"{wrapper}"
        self.env["FAKE_OPERATOR"] = "someone-else"
        proc = self.start(self.open_args())
        self.read_until(proc, "公開網址")
        proc.send_signal(signal.SIGTERM)
        proc.communicate(timeout=15)
        self.assertIn("wrapper", self.calls())
        self.assertNotIn("sudo", self.calls())

    # ======================================================================
    # close：收掉留下來的 Funnel
    # ======================================================================

    def test_close_turns_off_leftover_funnel(self):
        (self.state / "bg-funnel-8443").write_text("http://127.0.0.1:8000")
        result = subprocess.run(
            [*FUNNEL, "close", "--https", "8443"],
            env=self.env, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(self.funnel_open())
        self.assertIn("Funnel :8443 已收乾淨", result.stdout)

    def test_close_is_safe_to_rerun(self):
        result = subprocess.run(
            [*FUNNEL, "close", "--https", "8443"],
            env=self.env, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Funnel :8443 已收乾淨", result.stdout)

    def test_close_fails_when_public_url_still_answers_though_status_shows_nothing(self):
        # 前景 Funnel 不列在 status（# Funnel on: 後接 No serve config），但行程還在、公網還回 401
        self.env["FAKE_STATUS_HIDES_FG"] = "1"
        (self.state / "fg-funnel-8443").write_text("http://127.0.0.1:8000")
        result = subprocess.run(
            [*FUNNEL, "close", "--https", "8443"],
            env=self.env, capture_output=True, text=True, timeout=30,
        )
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("已收乾淨", result.stdout)
        self.assertIn("401", result.stdout)

    def test_sigterm_stops_windows_tailscale_left_behind_by_powershell(self):
        # 從 WSL 叫 Windows 的 tailscale：停掉 powershell.exe 不會停掉 tailscale.exe，腳本要自己停
        self.use_windows("TAILSCALE", "tailscale")
        self.env["FAKE_STATUS_HIDES_FG"] = "1"
        proc = self.start(self.open_args())
        out = self.read_until(proc, "公開網址")
        proc.send_signal(signal.SIGTERM)
        rest, _ = proc.communicate(timeout=30)
        self.assertEqual(proc.returncode, 0, out + rest)
        self.assertIn("Stop-Process", self.calls())
        self.assertFalse(self.funnel_open())
        self.assertIn("行程剩 0 個", rest)
        self.assertIn("Funnel :8443 已收乾淨", rest)

    def test_open_refuses_when_public_url_already_answers(self):
        # status 看不到的前景 Funnel 佔著這個 port：從公網打得到就不開
        self.env["FAKE_STATUS_HIDES_FG"] = "1"
        (self.state / "fg-funnel-8443").write_text("http://127.0.0.1:3000")
        proc = self.start(self.open_args())
        out, _ = proc.communicate(timeout=15)
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn("funnel --https=8443 http", self.calls())

    # ======================================================================
    # verify、check-closed：Funnel 開在別台（使用者貼指令開的），只從這邊驗
    # ======================================================================

    def funnel_verify_args(self, url=f"https://{HOST}:8443", header_cmd=None):
        return [
            *FUNNEL, "verify", "--url", url, "--path", "/mcp",
            "--expect-without", "401", "--expect-with", "200",
            "--auth-header-cmd", header_cmd or self.header_cmd, "--", "-X", "POST",
        ]

    def test_verify_checks_a_funnel_opened_elsewhere(self):
        (self.state / "remote-up").touch()
        result = subprocess.run(self.funnel_verify_args(), env=self.env, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("不帶驗證=401（要 401），帶驗證=200（要 200）", result.stdout)
        self.assertIn(f"公開網址：https://{HOST}:8443/mcp", result.stdout)
        self.assertIn(f"--resolve {HOST}:8443:{PUBLIC_IP}", self.calls())
        self.assertNotIn("tailscale funnel", self.calls())

    def test_verify_rejects_urls_that_are_not_funnel(self):
        result = subprocess.run(self.funnel_verify_args(url=f"https://{QUICK_HOST}"),
                                env=self.env, capture_output=True, text=True, timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("curl", self.calls())

    def test_check_closed_passes_only_when_public_url_is_unreachable(self):
        args = [*FUNNEL, "check-closed", "--url", f"https://{HOST}:8443"]
        (self.state / "remote-up").touch()
        still = subprocess.run(args, env=self.env, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(still.returncode, 0, still.stdout)
        (self.state / "remote-up").unlink()
        gone = subprocess.run(args, env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(gone.returncode, 0, gone.stdout)
        self.assertIn("000", gone.stdout)


class QuickTunnelTest(FakeBinTest):
    def quick_args(self, *extra, header_cmd=None):
        return [
            *QUICK, "open", "--port", "8000", "--host-header", "localhost",
            "--path", "/mcp", "--expect-without", "401", "--expect-with", "200",
            "--auth-header-cmd", header_cmd or self.header_cmd, *extra,
            "--", "-X", "POST", "-d", "{}",
        ]

    def tunnel_running(self):
        return (self.state / "cloudflared-running").exists()

    # ======================================================================
    # open：本機有 cloudflared，開、驗證、停著；收到 SIGTERM 就收掉
    # ======================================================================

    def test_open_verifies_then_stops_cloudflared_on_sigterm(self):
        proc = self.start(self.quick_args())
        out = self.read_until(proc, "公開網址")
        self.assertIn(f"https://{QUICK_HOST}/mcp", out)
        self.assertIn("不帶驗證=401（要 401）", out)
        self.assertIn("帶驗證=200（要 200）", out)
        self.assertTrue(self.tunnel_running())
        # app 留在 loopback：cloudflared 把 Host 改寫成 app 要的
        self.assertIn("cloudflared tunnel --url http://127.0.0.1:8000 --http-host-header localhost", self.calls())
        self.assertIn(f"--resolve {QUICK_HOST}:443:{PUBLIC_IP}", self.calls())

        proc.send_signal(signal.SIGTERM)
        rest, _ = proc.communicate(timeout=15)
        self.assertEqual(proc.returncode, 0, out + rest)
        self.assertFalse(self.tunnel_running())
        self.assertIn("cloudflared → :8000 剩 0 個（要 0）", rest)

    def test_open_keeps_auth_header_out_of_curl_argv(self):
        proc = self.start(self.quick_args())
        self.read_until(proc, "公開網址")
        proc.send_signal(signal.SIGTERM)
        proc.communicate(timeout=15)
        self.assertNotIn(KEY, self.calls())

    def test_open_leaves_host_alone_without_host_header(self):
        args = self.quick_args()
        i = args.index("--host-header")
        del args[i:i + 2]
        proc = self.start(args)
        self.read_until(proc, "公開網址")
        proc.send_signal(signal.SIGTERM)
        proc.communicate(timeout=15)
        self.assertNotIn("--http-host-header", self.calls())

    def test_open_fails_and_stops_cloudflared_when_verification_fails(self):
        proc = self.start(self.quick_args(header_cmd="echo 'Authorization: Bearer wrong'"))
        out, _ = proc.communicate(timeout=15)
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn("公開網址", out)
        self.assertIn("帶驗證=401（要 200）", out)
        self.assertFalse(self.tunnel_running())
        self.assertIn("剩 0 個", out)

    def test_open_fails_when_cloudflared_gives_no_url(self):
        self.env["FAKE_CF_FAIL"] = "1"
        proc = self.start(self.quick_args())
        out, _ = proc.communicate(timeout=15)
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn("公開網址", out)
        # 把 cloudflared 的錯誤帶出來，不用另外翻 log
        self.assertIn("failed to request quick Tunnel", out)

    def test_open_says_how_to_install_when_cloudflared_missing(self):
        self.env["CLOUDFLARED"] = str(self.bin / "no-such-cloudflared")
        proc = self.start(self.quick_args())
        out, _ = proc.communicate(timeout=15)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("Cloudflare.cloudflared", out)

    # ======================================================================
    # verify：cloudflared 跑在別台（使用者貼指令開的），只從這邊驗
    # ======================================================================

    def verify_args(self, url=f"https://{QUICK_HOST}", header_cmd=None):
        return [
            *QUICK, "verify", "--url", url, "--path", "/mcp",
            "--expect-without", "401", "--expect-with", "200",
            "--auth-header-cmd", header_cmd or self.header_cmd, "--", "-X", "POST",
        ]

    def test_verify_passes_and_prints_endpoint(self):
        (self.state / "remote-up").touch()
        result = subprocess.run(self.verify_args(), env=self.env, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("不帶驗證=401（要 401），帶驗證=200（要 200）", result.stdout)
        self.assertIn(f"公開網址：https://{QUICK_HOST}/mcp", result.stdout)
        self.assertNotIn("cloudflared", self.calls())

    def test_verify_fails_on_wrong_key(self):
        (self.state / "remote-up").touch()
        result = subprocess.run(self.verify_args(header_cmd="echo 'Authorization: Bearer wrong'"),
                                env=self.env, capture_output=True, text=True, timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("公開網址", result.stdout)

    def test_verify_rejects_urls_that_are_not_quick_tunnels(self):
        result = subprocess.run(self.verify_args(url="https://example.com"),
                                env=self.env, capture_output=True, text=True, timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("curl", self.calls())

    def test_sigterm_stops_windows_cloudflared_and_checks_public_url(self):
        # 從 WSL 叫 Windows 的 cloudflared：停掉 powershell.exe 不會停掉 cloudflared.exe，腳本要自己停
        self.use_windows("CLOUDFLARED", "cloudflared")
        proc = self.start(self.quick_args())
        out = self.read_until(proc, "公開網址")
        proc.send_signal(signal.SIGTERM)
        rest, _ = proc.communicate(timeout=30)
        self.assertEqual(proc.returncode, 0, out + rest)
        self.assertIn("Stop-Process", self.calls())
        self.assertFalse(self.tunnel_running())
        self.assertIn("cloudflared → :8000 剩 0 個（要 0）", rest)
        self.assertIn("530", rest)

    def test_check_closed_fails_while_quick_tunnel_still_answers(self):
        (self.state / "remote-up").touch()
        result = subprocess.run([*QUICK, "check-closed", "--url", f"https://{QUICK_HOST}"],
                                env=self.env, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(result.returncode, 0, result.stdout)

    # ======================================================================
    # close：收掉留下來的 quick tunnel
    # ======================================================================

    def test_close_stops_leftover_tunnel_for_that_port_only(self):
        port = 18765  # 避開這台上可能真的在跑的 tunnel
        cf = str(self.bin / "cloudflared")
        mine = subprocess.Popen([cf, "tunnel", "--url", f"http://127.0.0.1:{port}"], env=self.env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        other = subprocess.Popen([cf, "tunnel", "--url", f"http://127.0.0.1:{port + 1}"], env=self.env,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for p in (mine, other):
            self.addCleanup(p.wait)
            self.addCleanup(p.kill)
        result = subprocess.run([*QUICK, "close", "--port", str(port)],
                                env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"cloudflared → :{port} 剩 0 個（要 0）", result.stdout)
        mine.wait(timeout=5)
        self.assertIsNone(other.poll())

    def test_close_is_safe_to_rerun(self):
        result = subprocess.run([*QUICK, "close", "--port", "18765"],
                                env=self.env, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("剩 0 個", result.stdout)


class EntryTest(FakeBinTest):
    """remote-access 入口本身：--help，以及舊名 alias 跟新入口行為一樣。"""

    def help_of(self, args):
        result = subprocess.run([*args, "--help"], env=self.env, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_help_lists_subcommands(self):
        out = self.help_of([sys.executable, str(ENTRY)])
        self.assertIn("funnel", out)
        self.assertIn("quick-tunnel", out)

    def test_subcommand_help_shows_its_own_actions(self):
        for args in (FUNNEL, QUICK):
            with self.subTest(args=args[-1]):
                out = self.help_of(args)
                for action in ("open", "verify", "check-closed", "close"):
                    self.assertIn(action, out)

    def test_unknown_subcommand_fails(self):
        result = subprocess.run([sys.executable, str(ENTRY), "ngrok"], env=self.env, capture_output=True, text=True,
                                timeout=15)
        self.assertNotEqual(result.returncode, 0)


# ==========================================================================
# up／down：tailscale-serve 模式接一台 windows-mcp
# ==========================================================================

UP = [sys.executable, str(ENTRY), "up"]
DOWN = [sys.executable, str(ENTRY), "down"]
PS = [sys.executable, str(ENTRY), "ps"]
WIN_HOST = "box.tail123.ts.net"
EC2_IP = "100.100.7.68"
SERVE_KEY = "fixed-key-0123456789"

# 假 ssh：`ssh -G <host>` 印 hostname（<host>.tail123.ts.net）；送去 Windows 的 PowerShell 一律是 -EncodedCommand，
# 解開後照第一行的 `# remote-access:<動作>` 模擬那台。每台的狀態放 $FAKE_STATE/<host>/，用檔案代表：
#   desktop（有人登入桌面）、task（常駐 task 在）、listen（windows-mcp 聽著；內容 other:… 是別的程式）、
#   serve（tailscale serve 開著；內容 other 是別人的）、config（server 讀的設定檔，內容是 key）、
#   keyfile（sftp 放上來的 key 暫存檔，start 讀完就刪）、cdp-id（那台 Chrome 的 browser GUID；identity 回 ws://127.0.0.1:9222/devtools/browser/<GUID>）、
#   procs（命令列對得上 match 的行程數）
# argv 記在 calls，解開的 script 記在 scripts。stdin 一律不讀：實機上 PowerShell 經 ssh 讀 stdin 偶爾收不到。
FAKE_SSH = r"""#!/usr/bin/env python3
import base64, os, sys
from pathlib import Path
argv = sys.argv[1:]
host = argv[1] if argv[0] == "-G" else argv[argv.index("powershell") - 1] if "powershell" in argv else argv[-1]
# FAKE_ALIASES="別名=本名,…"：同一行 Host 的另一個名字，連到同一台
aliases = dict(a.split("=") for a in os.environ.get("FAKE_ALIASES", "").split(",") if a)
host = aliases.get(host, host)
st = Path(os.environ["FAKE_STATE"]) / host
st.mkdir(exist_ok=True)
with open(st / "calls", "a") as f:
    f.write("ssh " + " ".join(argv) + "\n")
if argv[0] == "-G":
    # FAKE_LOCAL_HOST：這個 Host 指到 agent 這台自己（HostName 第一段是這台的 hostname）
    import socket
    local = host == os.environ.get("FAKE_LOCAL_HOST")
    print("hostname " + (socket.gethostname() + ".tail123.ts.net" if local else os.environ.get("FAKE_HOSTNAME", host + ".tail123.ts.net")))
    sys.exit(0)
host = aliases.get(argv[argv.index("powershell") - 1], "") if "powershell" in argv else ""
host = host or (argv[argv.index("powershell") - 1] if "powershell" in argv else "")
if host and os.environ.get("FAKE_ONLY_HOST") and host != os.environ["FAKE_ONLY_HOST"]:
    sys.exit(255)
# FAKE_HANG_HOST：那台連上後 PowerShell 卡住（ConnectTimeout 管不到）
if host and host == os.environ.get("FAKE_HANG_HOST"):
    import time
    time.sleep(30)
# ControlMaster：master 檔代表開著，內容是 -L 的參數；-O check／exit 看它
if "-O" in argv:
    op = argv[argv.index("-O") + 1]
    if not (st / "master").exists():
        sys.exit(255)
    if op == "exit":
        (st / "master").unlink()
    sys.exit(0)
if "-M" in argv:
    if os.environ.get("FAKE_MASTER_FAIL"):
        sys.exit(255)
    (st / "master").write_text(argv[argv.index("-L") + 1])
    sys.exit(0)
if "-EncodedCommand" not in argv:
    sys.exit("fake ssh: 只認 -EncodedCommand")
script = base64.b64decode(argv[argv.index("-EncodedCommand") + 1]).decode("utf-16-le")
with open(st / "scripts", "a") as f:
    f.write(script + "\n=====\n")
action = script.split("# remote-access:", 1)[1].split()[0]
has = lambda n: (st / n).exists()
read = lambda n: (st / n).read_text() if has(n) else ""
def probe():
    print("desktop=" + ("1" if has("desktop") else "0"))
    print("task=" + ("1" if has("task") else "0"))
    listen = read("listen")
    if listen.startswith("other") and "-replace '[^\\x20-\\x7e]', '?'" in script:
        listen = "".join(c if " " <= c <= "~" else "?" for c in listen)
    line = "listen=" + ("none" if not has("listen") else listen if listen.startswith("other") else "ours")
    # PowerShell 5.1 經 ssh 照 console code page（Big5）送出
    sys.stdout.flush(); sys.stdout.buffer.write((line + "\n").encode("big5", "replace")); sys.stdout.flush()
    print("serve=" + ("none" if not has("serve") else "other" if read("serve") == "other" else "ours"))
    print("procs=" + (read("procs") or ("1" if has("listen") else "0")))
# 模擬 PowerShell 5.1 經 ssh 的雜訊：CLIXML 進度訊息、Big5 中文
sys.stdout.buffer.write("#< CLIXML\n準備中\n".encode("big5"))
sys.stdout.flush()
if action == "probe":
    probe()
elif action == "identity":
    # FAKE_IDENTITY_DOWN：這次 ssh 連不上（255）
    if os.environ.get("FAKE_IDENTITY_DOWN"):
        sys.exit(255)
    print("id=ws://127.0.0.1:9222/devtools/browser/" + read("cdp-id"))
elif action == "start" and "$create" not in script:
    # 沒有 key 的服務（browser）：只叫起已經建好的 task
    if not has("task"):
        print("error=notask"); sys.exit(1)
    (st / "listen").write_text("ours")
    print("started=1")
elif action == "start":
    key = read("keyfile").strip()
    if has("keyfile"):
        (st / "keyfile").unlink()
    if not key:
        print("error=nokey"); sys.exit(1)
    if not has("task"):
        if "$create = $true" not in script:
            print("error=notask"); sys.exit(1)
        (st / "task").write_text("")
    (st / "config").write_text(key)
    if os.environ.get("FAKE_NO_LISTEN"):
        print("error=nolisten"); sys.exit(1)
    (st / "listen").write_text("ours")
    if "$serve = $true" in script:
        (st / "serve").write_text("ours")
    print("started=1")
elif action == "stop":
    was = 0
    if has("listen") and not read("listen").startswith("other"):
        (st / "listen").unlink(); was = 1
    if has("serve") and read("serve") != "other":
        (st / "serve").unlink(); was = 1
    for n in ("config", "keyfile"):
        if has(n):
            (st / n).unlink()
    if "$keep = $false" in script and has("task"):
        (st / "task").unlink()
    print(f"was_running={was}")
elif action.startswith("cua-"):
    # 那台的 Cua：workspace（up 開的）、daemon（mine／foreign）、cua/（sftp 放上去的檔案）、
    # cua-error（cua-up 或 cua-probe 要回的錯誤，內容是「動作 錯誤」）、cua-reply（tool 回的 {code, out, err, png}）
    import json, re, shutil
    if read("cua-error").split()[:1] == [action]:
        print("error=" + read("cua-error").split()[1]); sys.exit(1)
    if action == "cua-probe":
        print("state=" + ("none" if not has("workspace") else read("daemon") or "dead"))
    elif action == "cua-up":
        (st / "workspace").write_text("")
        print("daemon=" + {"mine": "running", "foreign": "foreign"}.get(read("daemon"), "started"))
        if not has("daemon"):
            (st / "daemon").write_text("mine")
    elif action == "cua-health":
        typed = re.search(r'pane run \$CallPane "\$Run (.*?)"', script).group(1)
        with open(st / "typed", "a") as f:
            f.write(typed + "\n")
        reply = json.loads(read("cua-reply") or "{}")
        print("health=" + (read("cua-health-result") or ("exit" if reply.get("code", 0) else "ok")))
    elif action == "cua-call":
        typed = re.search(r'pane run \$CallPane "\$Run (.*?)"', script).group(1)
        with open(st / "typed", "a") as f:
            f.write(typed + "\n")
        infile = st / "cua" / (typed.split()[1] + ".in")
        (st / "got").write_bytes(infile.read_bytes())
        infile.unlink()
        if os.environ.get("FAKE_CUA_DROP"):  # tool 跑了，結果傳回來之前 ssh 斷線
            sys.exit(255)
        reply = {"code": 0, "out": "{}", **json.loads(read("cua-reply") or "{}")}
        for k in ("out", "err", "png"):
            print(k + "=" + base64.b64encode(reply.get(k, "").encode()).decode())
        print("code=%s" % reply["code"])
    elif action == "cua-down":
        was = int(has("workspace"))
        if read("daemon") == "mine":
            (st / "daemon").unlink()
        if was:
            (st / "workspace").unlink()
        shutil.rmtree(st / "cua", ignore_errors=True)
        print(f"others={int(has('daemon'))}\nwas_running={was}\nclean=1")
"""

# 假 sftp：`sftp -b - <host>` 從 stdin 讀批次指令，put 的檔案內容放到那台的 keyfile；argv 記在 calls
FAKE_SFTP = r"""#!/usr/bin/env python3
import os, shlex, sys
from pathlib import Path
host = sys.argv[-1]
aliases = dict(a.split("=") for a in os.environ.get("FAKE_ALIASES", "").split(",") if a)
st = Path(os.environ["FAKE_STATE"]) / aliases.get(host, host)
st.mkdir(exist_ok=True)
with open(st / "calls", "a") as f:
    f.write("sftp " + " ".join(sys.argv[1:]) + "\n")
if os.environ.get("FAKE_SFTP_FAIL"):
    sys.exit(1)
for line in sys.stdin:
    words = shlex.split(line)
    if words[:1] == ["put"] and words[2].startswith(".remote-access-cua/"):
        (st / "cua").mkdir(exist_ok=True)
        (st / "cua" / words[2].rsplit("/", 1)[1]).write_bytes(Path(words[1]).read_bytes())
    elif words[:1] == ["put"]:
        (st / "keyfile").write_text(Path(words[1]).read_text())
        (st / "putfrom").write_text(words[1])
"""

FAKE_SERVE_TAILSCALE = r"""#!/usr/bin/env bash
echo "tailscale $*" >> "$FAKE_STATE/calls"
if [ "$1 $2 $3" = "ip -4 agent-controller" ]; then echo "__EC2_IP__"; exit 0; fi
exit 1
""".replace("__EC2_IP__", EC2_IP)

# 假 curl：serve 打 https://<host>.tail123.ts.net/…，狀態在 $FAKE_STATE/<host>/；forward 打本機 port，
# 當成轉到 master（-L 的參數）開在那個 port 的那台，都沒有就當成 box。
# windows-mcp 聽著、serve（或轉發）開著時，帶的 key 跟那台 config 一樣回 200，否則 401；沒開回 000
# /json/version（browser）沒有驗證：$FAKE_STATE/local-cdp.json 在時代表這台的 port 上是別支 Chrome，回它；
# 不然轉發開著、Chrome 聽著就回 box 那支。跟真的 Chrome 一樣，webSocketDebuggerUrl 的 host:port 照請求的 Host
# （預設是網址的 host:port），路徑 /devtools/browser/<cdp-id> 才是那支。不帶 -w 時印 body
FAKE_SERVE_CURL = r"""#!/usr/bin/env bash
header=""; url=""
for a in "$@"; do case "$a" in http*) url="$a" ;; esac; done
case "$url" in
  http://127.0.0.1:*) port=${url#http://127.0.0.1:}; port=${port%%/*}; host=box
    for m in "$FAKE_STATE"/*/master; do
      case "$(cat "$m" 2>/dev/null)" in "127.0.0.1:$port:"*) host=$(basename "$(dirname "$m")") ;; esac
    done ;;
  *) host="${url#https://}"; host="${host%%.*}" ;;
esac
state="$FAKE_STATE/$host"; mkdir -p "$state"
printf 'curl' >> "$state/calls"; printf ' %q' "$@" >> "$state/calls"; echo >> "$state/calls"
case "$url" in */json/version)
  if [ -e "$FAKE_STATE/local-cdp.json" ]; then body=$(cat "$FAKE_STATE/local-cdp.json")
  elif [ -e "$state/master" ] && [ "$(cat "$state/listen" 2>/dev/null)" = ours ]; then
    hostport=${url#http://}; hostport=${hostport%%/*}
    for a in "$@"; do case "$a" in "Host: "*) hostport=${a#Host: } ;; esac; done
    body="{\"webSocketDebuggerUrl\": \"ws://$hostport/devtools/browser/$(cat "$state/cdp-id")\", \"User-Agent\": \"Mozilla/5.0 (Windows NT 10.0) Chrome/142\"}"
  else printf 000; exit 7; fi
  case " $* " in *" -w "*) printf 200 ;; *) printf '%s' "$body" ;; esac
  exit 0 ;;
esac
while [ $# -gt 0 ]; do
  if [ "$1" = -H ] && [ "${2:0:1}" = @ ]; then header=$(cat "${2:1}"); fi
  shift
done
if [ -n "$FAKE_VERIFY_500" ]; then printf 500; exit 0; fi
# forward：打本機 port，要 ControlMaster 開著；serve：打 ts.net，要 serve 開著
case "$url" in http://127.0.0.1:*) up="$state/master" ;; *) up="$state/serve" ;; esac
if [ ! -e "$up" ] || [ "$(cat "$state/listen" 2>/dev/null)" != ours ]; then printf 000; exit 7; fi
if [ "$header" = "Authorization: Bearer $(cat "$state/config")" ]; then printf 200; else printf 401; fi
"""


class ServeFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.base, self.bin, home = root / "state", root / "bin", root / "home"
        self.state = self.base / "box"
        for d in (self.state, self.bin, home / ".ssh"):
            d.mkdir(parents=True)
        (home / ".ssh" / "config").write_text(
            "Host *\n  ServerAliveInterval 30\n\nHost box\n  HostName box.tail123.ts.net\n\nhost other-box\n\nHost laptop\n")
        # up、ps 照網址從這份找 MCP 名稱
        self.mcp_file = root / "mcp.yaml"
        self.mcp_file.write_text(
            "servers:\n  windows-mcp-box:\n    url: https://box.tail123.ts.net/mcp\n"
            "  windows-mcp-laptop:\n    url: https://laptop.tail123.ts.net/mcp\n")
        for name, body in (("ssh", FAKE_SSH), ("sftp", FAKE_SFTP), ("tailscale", FAKE_SERVE_TAILSCALE),
                           ("curl", FAKE_SERVE_CURL)):
            path = self.bin / name
            path.write_text(body)
            path.chmod(0o755)
        (self.state / "desktop").write_text("")
        self.env = {
            **os.environ,
            "HOME": str(home),
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "FAKE_STATE": str(self.base),
            "REMOTE_ACCESS_MCP_FILE": str(self.mcp_file),
            "EXPOSE_PORT_PROBE_INTERVAL": "0",
            "WINDOWS_MCP_AUTH_KEY": "env-key-is-ignored-0123",  # 不讀環境變數：放錯的值
        }
        self.env.pop("REMOTE_ACCESS_SERVICES", None)
        self.env["XDG_CONFIG_HOME"] = str(home / ".config")
        self.services_file = home / ".config" / "remote-access" / "services.yaml"
        self.services_file.parent.mkdir(parents=True)
        shutil.copyfile(SERVICES, self.services_file)
        self.set_key("WINDOWS_MCP_AUTH_KEY", SERVE_KEY)

    def set_key(self, name, value):
        """改 HOME 底下 auth.env 裡 name 那行；value=None 刪掉。"""
        path = Path(self.env["HOME"]) / ".config" / "windows-mcp" / "auth.env"
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [l for l in (path.read_text().splitlines() if path.exists() else []) if not l.startswith(f"export {name}=")]
        if value is not None:
            lines.append(f"export {name}='{value}'")
        path.write_text("".join(l + "\n" for l in lines))

    def ps_rows(self, *args):
        code, out = self.run_cli([*PS, *args])
        self.assertEqual(code, 0, out)
        return [line.split() for line in out.splitlines() if line.startswith("windows-mcp ")], out

    def run_cli(self, args):
        result = subprocess.run(args, env=self.env, capture_output=True, text=True, timeout=30)
        return result.returncode, result.stdout + result.stderr

    def read(self, name):
        path = self.state / name
        return path.read_text() if path.exists() else ""

    def has(self, name):
        return (self.state / name).exists()


class ServeTest(ServeFixture):
    def test_up_starts_server_opens_serve_and_verifies(self):
        code, out = self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        self.assertEqual(code, 0, out)
        self.assertIn("不帶驗證=401（要 401）", out)
        self.assertIn("帶驗證=200（要 200）", out)
        self.assertIn(f"https://{WIN_HOST}/mcp", out)
        # 一筆 MCP 接所有機器（remote-access mcp），印名稱和要帶的 host
        self.assertIn("MCP：windows-mcp，工具帶 host: box", out)
        self.assertIn("/mcp 重連一次", out)
        # key 經 sftp 到那台、寫進設定檔，暫存檔讀完就刪；allowlist 是假控制端的 tailnet IP
        self.assertEqual(self.read("config"), SERVE_KEY)
        self.assertFalse(self.has("keyfile"))
        self.assertIn(EC2_IP, self.read("scripts"))
        self.assertTrue(self.has("task") and self.has("listen") and self.has("serve"))


    def test_key_stays_out_of_argv_scripts_and_output(self):
        code, out = self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        self.assertEqual(code, 0, out)
        code2, out2 = self.run_cli([*DOWN, "windows-mcp", "box"])
        self.assertEqual(code2, 0, out2)
        # calls 有 ssh／curl／tailscale 的參數，scripts 有送去那台的 PowerShell（含 task 定義）
        for where in (out, out2, self.read("calls"), self.read("scripts"), (self.base / "calls").read_text()):
            self.assertNotIn(SERVE_KEY, where)

    def test_key_goes_by_sftp_and_local_copy_is_removed(self):
        code, out = self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        self.assertEqual(code, 0, out)
        self.assertIn("sftp ", self.read("calls"))
        self.assertFalse(Path(self.read("putfrom")).exists())

    def test_up_stops_when_key_upload_fails(self):
        self.env["FAKE_SFTP_FAIL"] = "1"
        code, out = self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        self.assertEqual(code, 1, out)
        self.assertIn("sftp", out)
        self.assertNotIn(SERVE_KEY, out)
        self.assertFalse(self.has("task") or self.has("listen") or self.has("serve") or self.has("config"))

    def test_ours_is_always_wrapped_in_an_array(self):
        # PowerShell 函式回傳會攤開陣列，只剩一個時 5.1 的 CimInstance 沒有 .Count（實機上 up 因此一直等不到 server）
        self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        self.run_cli([*DOWN, "windows-mcp", "box"])
        scripts = self.read("scripts")
        self.assertIn("@(Ours)", scripts)
        self.assertNotRegex(scripts, r"(?<!@)\(Ours\)|=\s*Ours\b")

    def test_ps_lists_a_machine_with_two_host_names_once(self):
        # `Host box box-alias`：兩個名字都能用，但 ps、key rotate 只算一台
        cfg = Path(self.env["HOME"]) / ".ssh" / "config"
        cfg.write_text(cfg.read_text().replace("Host box\n", "Host box box-alias\n"))
        self.env["FAKE_ALIASES"] = "box-alias=box"
        code, out = self.run_cli([*UP, "windows-mcp", "box-alias", "--create-task"])
        self.assertEqual(code, 0, out)
        rows, out = self.ps_rows()
        self.assertEqual(len(rows), 1, out)

    def test_windows_commands_are_encoded(self):
        self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        ssh_calls = [c for c in self.read("calls").splitlines() if c.startswith("ssh ") and " -G " not in c]
        self.assertTrue(ssh_calls)
        for c in ssh_calls:
            self.assertIn("-EncodedCommand", c)

    def test_up_refuses_without_desktop_session(self):
        (self.state / "desktop").unlink()
        code, out = self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        self.assertEqual(code, 1, out)
        self.assertIn("請先登入 box 的桌面", out)
        self.assertFalse(self.has("task") or self.has("listen") or self.has("config"))

    def test_up_asks_before_creating_resident_task(self):
        code, out = self.run_cli([*UP, "windows-mcp", "box"])
        self.assertEqual(code, 1, out)
        self.assertIn("--create-task", out)
        self.assertFalse(self.has("task") or self.has("listen") or self.has("config"))
        # task 已經在的機器不用再加
        (self.state / "task").write_text("")
        code, out = self.run_cli([*UP, "windows-mcp", "box"])
        self.assertEqual(code, 0, out)

    def test_up_tears_down_when_verification_fails(self):
        self.env["FAKE_VERIFY_500"] = "1"
        code, out = self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        self.assertEqual(code, 1, out)
        self.assertIn("已收掉", out)
        self.assertFalse(self.has("listen") or self.has("serve") or self.has("config"))
        self.assertTrue(self.has("task"))  # keep: true

    def test_up_tears_down_when_server_never_listens(self):
        self.env["FAKE_NO_LISTEN"] = "1"
        code, out = self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        self.assertEqual(code, 1, out)
        self.assertIn("沒在 8000 起來", out)
        self.assertFalse(self.has("config"))

    def test_up_twice_reports_running(self):
        self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        code, out = self.run_cli([*UP, "windows-mcp", "box"])
        self.assertEqual(code, 0, out)
        self.assertIn("已經起好", out)
        self.assertEqual(self.read("scripts").count("# remote-access:start"), 1)

    def test_up_restarts_when_running_server_has_another_key(self):
        self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        self.set_key("WINDOWS_MCP_AUTH_KEY", "rotated-key-9876543210")
        code, out = self.run_cli([*UP, "windows-mcp", "box"])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read("config"), "rotated-key-9876543210")

    def test_up_reads_key_from_key_env(self):
        self.set_key("WINDOWS_MCP_AUTH_KEY", None)
        self.set_key("CLIENT_KEY", "client-key-0123456789")
        code, out = self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        self.assertEqual(code, 1, out)
        self.assertIn("auth.env 沒有 WINDOWS_MCP_AUTH_KEY", out)
        self.assertIn("remote-access key init", out)
        code, out = self.run_cli([*UP, "windows-mcp", "box", "--create-task", "--key-env", "CLIENT_KEY"])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read("config"), "client-key-0123456789")

    def test_up_refuses_when_port_is_taken_by_another_program(self):
        (self.state / "task").write_text("")
        (self.state / "listen").write_text("other:4242/nginx.exe")
        code, out = self.run_cli([*UP, "windows-mcp", "box"])
        self.assertEqual(code, 1, out)
        self.assertIn("4242/nginx.exe", out)
        self.assertEqual(self.read("listen"), "other:4242/nginx.exe")
        self.assertNotIn("# remote-access:start", self.read("scripts"))

    def test_up_refuses_when_port_is_taken_by_program_with_non_ascii_name(self):
        (self.state / "task").write_text("")
        (self.state / "listen").write_text("other:4242/記事本.exe")
        code, out = self.run_cli([*UP, "windows-mcp", "box"])
        self.assertEqual(code, 1, out)
        self.assertIn("4242/", out)
        self.assertNotIn("# remote-access:start", self.read("scripts"))

    def test_up_refuses_when_serve_is_used_by_someone_else(self):
        (self.state / "task").write_text("")
        (self.state / "serve").write_text("other")
        code, out = self.run_cli([*UP, "windows-mcp", "box"])
        self.assertEqual(code, 1, out)
        self.assertIn("tailscale serve", out)
        self.assertEqual(self.read("serve"), "other")

    def test_unknown_service_or_host_lists_choices(self):
        code, out = self.run_cli([*UP, "chrome", "box"])
        self.assertEqual(code, 1, out)
        self.assertIn("windows-mcp", out)
        code, out = self.run_cli([*DOWN, "windows-mcp", "nobox"])
        self.assertEqual(code, 1, out)
        self.assertIn("box、other-box、laptop", out)
        self.assertNotIn("ssh -o", self.read("calls"))

    def test_dry_run_does_not_touch_the_host(self):
        code, out = self.run_cli([*UP, "windows-mcp", "box", "--dry-run"])
        self.assertEqual(code, 0, out)
        self.assertIn(EC2_IP, out)
        code, out = self.run_cli([*DOWN, "windows-mcp", "box", "--dry-run"])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read("scripts"), "")

    def test_down_cleans_up_and_keeps_task(self):
        self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        code, out = self.run_cli([*DOWN, "windows-mcp", "box"])
        self.assertEqual(code, 0, out)
        self.assertIn("已收乾淨", out)
        self.assertFalse(self.has("listen") or self.has("serve") or self.has("config"))
        self.assertTrue(self.has("task"))

    def test_client_host_with_keep_false_leaves_no_task(self):
        # 客戶機器：在 services.yaml 用 hosts 覆寫那台的 start，task 用完就刪
        skill = Path(self.tmp.name) / "remote-access"
        shutil.copytree(RA_SCRIPTS.parent, skill)
        import yaml
        services = yaml.safe_load(self.services_file.read_text())
        services["services"]["windows-mcp"]["hosts"] = {
            "client-box": {"start": [{"task": {"name": "remote-access-windows-mcp", "keep": False}}]}}
        self.services_file.write_text(yaml.safe_dump(services, allow_unicode=True))
        with open(Path(self.env["HOME"]) / ".ssh" / "config", "a") as f:
            f.write("\nHost client-box\n  HostName client-box.tail123.ts.net\n")
        entry = [sys.executable, str(skill / "scripts" / "remote-access")]
        client = self.base / "client-box"
        client.mkdir()
        (client / "desktop").write_text("")
        # 不用 --create-task：task 不會留在那台
        code, out = self.run_cli([*entry, "up", "windows-mcp", "client-box"])
        self.assertEqual(code, 0, out)
        self.assertTrue((client / "task").exists() and (client / "listen").exists())
        code, out = self.run_cli([*entry, "down", "windows-mcp", "client-box"])
        self.assertEqual(code, 0, out)
        self.assertFalse(any((client / n).exists() for n in ("task", "listen", "serve", "config")))
        # 其他 host 照服務定義 keep: true
        self.run_cli([*entry, "up", "windows-mcp", "box", "--create-task"])
        self.run_cli([*entry, "down", "windows-mcp", "box"])
        self.assertTrue(self.has("task"))

    def test_down_when_not_running(self):
        code, out = self.run_cli([*DOWN, "windows-mcp", "box"])
        self.assertEqual(code, 0, out)
        self.assertIn("本來就沒開", out)

    def test_down_leaves_other_programs_alone(self):
        (self.state / "listen").write_text("other:4242/nginx.exe")
        (self.state / "serve").write_text("other")
        code, out = self.run_cli([*DOWN, "windows-mcp", "box"])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read("listen"), "other:4242/nginx.exe")
        self.assertEqual(self.read("serve"), "other")

    def test_up_says_when_mcp_yaml_has_no_entry_for_that_url(self):
        # services.yaml 沒寫 mcp 名稱的服務：照網址到 mcp.yaml 找
        import yaml
        services = yaml.safe_load(SERVICES.read_text())
        del services["services"]["windows-mcp"]["mcp"]
        path = Path(self.tmp.name) / "services.yaml"
        path.write_text(yaml.safe_dump(services, allow_unicode=True))
        self.env["REMOTE_ACCESS_SERVICES"] = str(path)
        self.mcp_file.write_text("servers: {}\n")
        code, out = self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        self.assertEqual(code, 0, out)
        self.assertIn(f"mcp.yaml 沒有網址是 https://{WIN_HOST}/mcp", out)

    def test_two_hosts_up_ps_lists_both_down_one_keeps_other(self):
        (self.base / "laptop").mkdir()
        (self.base / "laptop" / "desktop").write_text("")
        for host in ("box", "laptop"):
            code, out = self.run_cli([*UP, "windows-mcp", host, "--create-task"])
            self.assertEqual(code, 0, out)
        rows, _ = self.ps_rows()
        self.assertEqual(rows, [
            ["windows-mcp", "box", "tailscale-serve", f"https://{WIN_HOST}/mcp", "windows-mcp", "通過"],
            ["windows-mcp", "laptop", "tailscale-serve", "https://laptop.tail123.ts.net/mcp", "windows-mcp", "通過"],
        ])
        code, out = self.run_cli([*DOWN, "windows-mcp", "box"])
        self.assertEqual(code, 0, out)
        self.assertTrue((self.base / "laptop" / "listen").exists() and (self.base / "laptop" / "serve").exists())
        rows, _ = self.ps_rows()
        self.assertEqual([r[1] for r in rows], ["laptop"])
        rows, out = self.ps_rows("windows-mcp", "box")
        self.assertEqual(rows, [])
        self.assertIn("沒有在跑的服務", out)

    def test_ps_only_queries_hosts_that_were_up(self):
        # #157：不逐台掃 ssh config（慢，也會到客戶機器跑 PowerShell）
        rows, out = self.ps_rows()
        self.assertEqual(rows, [])
        self.assertIn("沒有 up 過", out)
        self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        rows, out = self.ps_rows()
        self.assertEqual([r[1] for r in rows], ["box"], out)
        for other in ("laptop", "other-box"):
            calls = self.base / other / "calls"
            self.assertNotIn("powershell", calls.read_text() if calls.exists() else "")

    def test_ps_lists_recorded_host_that_is_unreachable_or_stopped(self):
        self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        self.env["FAKE_ONLY_HOST"] = "nobody"
        rows, out = self.ps_rows()
        self.assertEqual(rows[0][1:3] + [" ".join(rows[0][5:])], ["box", "tailscale-serve", "ssh 連不上（重跑 up，不用了就 down）"], out)
        self.env.pop("FAKE_ONLY_HOST")
        # 那台重開機過：服務不在了，但記錄還在
        for name in ("listen", "serve"):
            (self.state / name).unlink()
        rows, out = self.ps_rows()
        self.assertEqual(" ".join(rows[0][5:]), "沒在跑（重跑 up，不用了就 down）", out)
        self.run_cli([*DOWN, "windows-mcp", "box"])
        rows, out = self.ps_rows()
        self.assertEqual(rows, [], out)

    def test_ps_queries_in_parallel_and_marks_a_hung_host_as_timeout(self):
        # #157：跟 docker-machine ls 一樣，多台同時查、每台有上限，一台卡住不拖垮整個 ps
        (self.base / "laptop").mkdir()
        (self.base / "laptop" / "desktop").write_text("")
        for host in ("box", "laptop"):
            self.run_cli([*UP, "windows-mcp", host, "--create-task"])
        self.env.update(FAKE_HANG_HOST="laptop", REMOTE_ACCESS_PROBE_TIMEOUT="2")
        start = time.monotonic()
        rows, out = self.ps_rows()
        self.assertLess(time.monotonic() - start, 15, out)
        self.assertEqual([(r[1], " ".join(r[5:])) for r in rows],
                         [("box", "通過"), ("laptop", "逾時（重跑 up，不用了就 down）")], out)

    def test_ps_with_unknown_host_says_unknown(self):
        code, out = self.run_cli([*PS, "windows-mcp", "no-such-host"])
        self.assertEqual(code, 1, out)
        self.assertIn("不認得的 host", out)

    def test_down_keeps_the_record_when_host_cannot_be_checked(self):
        self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        self.env["FAKE_ONLY_HOST"] = "nobody"
        code, out = self.run_cli([*DOWN, "windows-mcp", "box"])
        self.assertEqual(code, 1, out)
        self.assertIn("還沒收乾淨", out)
        self.env.pop("FAKE_ONLY_HOST")
        rows, out = self.ps_rows()
        self.assertEqual([r[1] for r in rows], ["box"], out)

    def test_ps_counts_one_machine_up_under_two_host_names_once(self):
        cfg = Path(self.env["HOME"]) / ".ssh" / "config"
        cfg.write_text(cfg.read_text().replace("Host box\n", "Host box box-alias\n"))
        self.env["FAKE_ALIASES"] = "box-alias=box"
        for name in ("box", "box-alias"):
            code, out = self.run_cli([*UP, "windows-mcp", name, "--create-task"])
            self.assertEqual(code, 0, out)
        rows, out = self.ps_rows()
        self.assertEqual(len(rows), 1, out)

    def test_ps_without_key_still_lists_but_says_not_verified(self):
        self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        self.set_key("WINDOWS_MCP_AUTH_KEY", None)
        rows, out = self.ps_rows()
        self.assertEqual(rows[0][-3:], ["沒驗證（auth.env", "沒有", "WINDOWS_MCP_AUTH_KEY）"], out)

    def test_ps_reports_failed_verification_without_touching_host(self):
        self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        self.set_key("WINDOWS_MCP_AUTH_KEY", "rotated-key-9876543210")
        rows, out = self.ps_rows()
        self.assertEqual(rows[0][-1], "沒通過", out)
        self.assertEqual(self.read("config"), SERVE_KEY)
        self.assertEqual(self.read("scripts").count("# remote-access:start"), 1)

    def test_ps_verifies_with_key_env(self):
        self.set_key("WINDOWS_MCP_AUTH_KEY", None)
        self.set_key("CLIENT_KEY", "client-key-0123456789")
        self.run_cli([*UP, "windows-mcp", "box", "--create-task", "--key-env", "CLIENT_KEY"])
        rows, out = self.ps_rows("--key-env", "CLIENT_KEY")
        self.assertEqual(rows[0][-1], "通過", out)

    def test_help(self):
        code, out = self.run_cli([*PS, "--help"])
        self.assertEqual(code, 0, out)
        self.assertIn("--key-env", out)
        for args in (UP, DOWN):
            code, out = self.run_cli([*args, "--help"])
            self.assertEqual(code, 0, out)
            self.assertIn("--dry-run", out)
        code, out = self.run_cli([sys.executable, str(ENTRY), "--help"])
        self.assertIn("up", out)
        self.assertIn("down", out)



# ==========================================================================
# up／down：ssh-forward 模式（ssh -L + ControlMaster）
# ==========================================================================

SERVICES = ROOT / "skills" / "remote-access" / "services.example.yaml"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ForwardTest(ServeFixture):
    """services.yaml 的 hosts 覆寫把 box 指定成 forward；假 ssh 也模擬 ControlMaster（master 檔）。"""

    def setUp(self):
        super().setUp()
        import yaml
        self.local_port = free_port()
        services = yaml.safe_load(SERVICES.read_text())
        svc = services["services"]["windows-mcp"]
        self.assertEqual(svc["mode"], "tailscale-serve")  # 預設維持 serve，forward 只靠 host 覆寫
        svc["local_port"] = self.local_port
        svc["hosts"] = {"box": {"mode": "ssh-forward"}}
        path = Path(self.tmp.name) / "services.yaml"
        path.write_text(yaml.safe_dump(services, allow_unicode=True))
        self.env["REMOTE_ACCESS_SERVICES"] = str(path)

    def test_forward_up_opens_control_master_and_verifies(self):
        code, out = self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        self.assertEqual(code, 0, out)
        self.assertIn("不帶驗證=401（要 401）", out)
        self.assertIn("帶驗證=200（要 200）", out)
        self.assertIn(f"http://127.0.0.1:{self.local_port}/mcp", out)
        self.assertEqual(self.read("master"), f"127.0.0.1:{self.local_port}:127.0.0.1:8000")
        self.assertEqual(self.read("config"), SERVE_KEY)
        # server 綁 127.0.0.1、不設 allowlist、不開 tailscale serve
        start = self.read("scripts").split("# remote-access:start", 1)[1]
        self.assertIn('host = `"127.0.0.1`"', start)
        self.assertNotIn("ip_allowlist", start)
        self.assertFalse(self.has("serve"))
        self.assertNotIn("tailscale ip", self.read("calls"))


    def test_forward_up_refuses_when_local_port_is_taken(self):
        (self.state / "task").write_text("")
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", self.local_port))
            taken.listen()
            code, out = self.run_cli([*UP, "windows-mcp", "box"])
        self.assertEqual(code, 1, out)
        self.assertIn(f"{os.getpid()}/python", out)  # 說出佔著的程式
        self.assertIn("不自動換 port", out)
        self.assertNotIn("# remote-access:start", self.read("scripts"))
        self.assertFalse(self.has("master"))

    def test_forward_up_tears_down_when_ssh_forward_fails(self):
        self.env["FAKE_MASTER_FAIL"] = "1"
        code, out = self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        self.assertEqual(code, 1, out)
        self.assertIn("ssh 轉發開不起來", out)
        self.assertFalse(self.has("listen") or self.has("config") or self.has("master"))

    def test_forward_up_twice_reports_running(self):
        self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        # master 拿著本機 port 不算被佔
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", self.local_port))
            taken.listen()
            code, out = self.run_cli([*UP, "windows-mcp", "box"])
        self.assertEqual(code, 0, out)
        self.assertIn("已經起好", out)
        self.assertEqual(self.read("scripts").count("# remote-access:start"), 1)

    def test_forward_ps_lists_local_port(self):
        self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        rows, out = self.ps_rows()
        self.assertEqual(rows, [["windows-mcp", "box", "ssh-forward", f"http://127.0.0.1:{self.local_port}/mcp", "windows-mcp", "通過"]])
        # 那台還在跑、這台的轉發斷了：照樣列出來，說驗不了
        (self.state / "master").unlink()
        rows, out = self.ps_rows()
        self.assertEqual(rows[0][2:5] + [" ".join(rows[0][5:])], ["ssh-forward", f"http://127.0.0.1:{self.local_port}/mcp", "windows-mcp", "在跑但轉發沒開（重跑 up，不用了就 down）"], out)
        self.run_cli([*DOWN, "windows-mcp", "box"])
        rows, out = self.ps_rows()
        self.assertEqual(rows, [], out)

    def test_forward_down_closes_control_master(self):
        self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        code, out = self.run_cli([*DOWN, "windows-mcp", "box"])
        self.assertEqual(code, 0, out)
        self.assertIn("已收乾淨", out)
        self.assertFalse(self.has("master") or self.has("listen") or self.has("config"))
        self.assertIn("-O exit", self.read("calls"))
        # ControlMaster 的 socket 在 agent 這台 HOME 底下的 state 目錄
        self.assertIn(str(Path(self.env["HOME"]) / ".local" / "state" / "remote-access"), self.read("calls"))
        code, out = self.run_cli([*DOWN, "windows-mcp", "box"])
        self.assertEqual(code, 0, out)
        self.assertIn("本來就沒開", out)

    def test_hosts_without_override_stay_serve(self):
        code, out = self.run_cli([*UP, "windows-mcp", "other-box", "--dry-run"])
        self.assertIn("tailscale serve", out)
        code, out = self.run_cli([*UP, "windows-mcp", "box", "--dry-run"])
        self.assertEqual(code, 0, out)
        self.assertIn("ssh ControlMaster", out)


class BrowserTest(ServeFixture):
    """browser：沒有 key、forward、task 由 browser-access 建好；本機 port 換成空的，不碰這台真的 9222。"""

    CDP_ID = "box-1111"

    def setUp(self):
        super().setUp()
        import yaml
        self.local_port = free_port()
        services = yaml.safe_load(SERVICES.read_text())
        svc = services["services"]["browser"]
        self.assertEqual((svc["mode"], svc["port"], svc["local_port"], svc["mcp_local_port"]), ("ssh-forward", 9222, "auto", 9222))
        # 寫死成空的 port，當成 chrome-devtools MCP 的 9222（up --local-port 9222 的情況）
        svc["local_port"] = svc["mcp_local_port"] = self.local_port
        path = Path(self.tmp.name) / "services.yaml"
        path.write_text(yaml.safe_dump(services, allow_unicode=True))
        self.env["REMOTE_ACCESS_SERVICES"] = str(path)
        self.set_key("WINDOWS_MCP_AUTH_KEY", None)  # browser 不用 key
        (self.state / "task").write_text("")
        (self.state / "cdp-id").write_text(self.CDP_ID)

    def other_chrome_on_local_port(self, ua):
        (self.base / "local-cdp.json").write_text(
            '{"webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/browser/other-2222", "User-Agent": "%s"}' % ua)

    def test_up_runs_task_forwards_and_checks_it_is_that_hosts_chrome(self):
        code, out = self.run_cli([*UP, "browser", "box"])
        self.assertEqual(code, 0, out)
        self.assertIn(f"網址：http://127.0.0.1:{self.local_port}/json/version", out)
        self.assertIn("接到的是 box 那支", out)
        self.assertIn("MCP：chrome-devtools，", out)
        self.assertEqual(self.read("master"), f"127.0.0.1:{self.local_port}:127.0.0.1:9222")
        # 不送 key、不寫設定檔、不建 task
        self.assertNotIn("sftp", self.read("calls"))
        self.assertFalse(self.has("config"))
        self.assertNotIn("Register-ScheduledTask", self.read("scripts"))

    def test_up_fails_and_closes_forward_when_it_reaches_another_chrome(self):
        self.other_chrome_on_local_port("Mozilla/5.0 (X11; Linux x86_64) HeadlessChrome/142")
        code, out = self.run_cli([*UP, "browser", "box"])
        self.assertEqual(code, 1, out)
        self.assertIn("接到的不是 box 那支", out)
        self.assertIn("other-2222", out)
        self.assertIn("HeadlessChrome", out)  # 說出接到的是誰
        self.assertFalse(self.has("master"))
        self.assertTrue(self.has("listen"))  # 使用者的 Chrome 不動

    def test_up_refuses_when_local_port_is_taken_and_says_whose_chrome(self):
        self.other_chrome_on_local_port("Mozilla/5.0 (Windows NT 10.0) Chrome/142 laptop")
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", self.local_port))
            taken.listen()
            code, out = self.run_cli([*UP, "browser", "box"])
        self.assertEqual(code, 1, out)
        self.assertIn(f"{os.getpid()}/python", out)
        self.assertIn("Chrome/142 laptop", out)
        self.assertIn("不自動換 port", out)
        self.assertNotIn("# remote-access:start", self.read("scripts"))
        self.assertFalse(self.has("master"))

    def test_up_without_task_says_the_skill_creates_it(self):
        (self.state / "task").unlink()
        for extra in ([], ["--create-task"]):
            code, out = self.run_cli([*UP, "browser", "box", *extra])
            self.assertEqual(code, 1, out)
            self.assertIn("由服務的 skill 建", out)
        self.assertNotIn("# remote-access:start", self.read("scripts"))

    def test_same_chrome_matches_although_local_port_differs(self):
        # Chrome 的 webSocketDebuggerUrl 的 host:port 跟著 Host 變：這台看到 local_port，那台看到 9222，只比 GUID
        self.assertNotEqual(self.local_port, 9222)
        code, out = self.run_cli([*UP, "browser", "box"])
        self.assertEqual(code, 0, out)
        self.assertIn("/devtools/browser/box-1111", out)
        self.assertNotIn("接到的不是", out)

    def test_cannot_compare_keeps_the_forward_and_says_why(self):
        self.env["FAKE_IDENTITY_DOWN"] = "1"
        code, out = self.run_cli([*UP, "browser", "box"])
        self.assertEqual(code, 1, out)
        self.assertIn("比對不了", out)
        self.assertIn("ssh 連不上", out)
        self.assertNotIn("接到的不是", out)
        self.assertTrue(self.has("master"))  # 轉發留著
        code, out = self.run_cli([*PS])
        self.assertIn("比對不了", out)
        del self.env["FAKE_IDENTITY_DOWN"]
        code, out = self.run_cli([*DOWN, "browser", "box"])
        self.assertEqual(code, 0, out)
        self.assertFalse(self.has("master"))

    def test_printed_values_from_the_other_side_are_ascii_only(self):
        (self.base / "local-cdp.json").write_text(
            '{"webSocketDebuggerUrl": "ws://x/devtools/browser/other", "User-Agent": "Chrome\\u001b[31m 中"}')
        code, out = self.run_cli([*UP, "browser", "box"])
        self.assertEqual(code, 1, out)
        self.assertIn("Chrome?[31m ?", out)
        self.assertNotIn("\x1b", out)

    def test_profile_open_without_debug_port_says_close_it_first(self):
        (self.state / "procs").write_text("3")
        code, out = self.run_cli([*UP, "browser", "box"])
        self.assertEqual(code, 1, out)
        self.assertIn("chrome-agent profile 的 Chrome 開著但沒開 9222", out)
        self.assertNotIn("# remote-access:start", self.read("scripts"))

    def test_down_dry_run_says_it_only_closes_the_forward(self):
        code, out = self.run_cli([*DOWN, "browser", "box", "--dry-run"])
        self.assertEqual(code, 0, out)
        self.assertIn("只關 ssh 轉發", out)
        self.assertNotIn("刪那台的設定檔", out)

    def test_up_when_chrome_is_already_open_only_adds_the_forward(self):
        (self.state / "listen").write_text("ours")
        (self.state / "task").unlink()  # 使用者自己開的：沒有 task 也接得上
        code, out = self.run_cli([*UP, "browser", "box"])
        self.assertEqual(code, 0, out)
        self.assertNotIn("收掉重起", out)
        self.assertNotIn("# remote-access:stop", self.read("scripts"))
        self.assertNotIn("# remote-access:start", self.read("scripts"))  # 不叫 task，不多彈視窗
        code, out = self.run_cli([*UP, "browser", "box"])
        self.assertEqual(code, 0, out)
        self.assertIn("已經起好", out)

    def test_ps_lists_browser_and_down_leaves_chrome_running(self):
        self.run_cli([*UP, "browser", "box"])
        code, out = self.run_cli([*PS])
        self.assertEqual(code, 0, out)
        row = [l.split() for l in out.splitlines() if l.startswith("browser ")]
        self.assertEqual(row, [["browser", "box", "ssh-forward", f"http://127.0.0.1:{self.local_port}/json/version",
                                "chrome-devtools", "通過"]], out)
        code, out = self.run_cli([*DOWN, "browser", "box"])
        self.assertEqual(code, 0, out)
        self.assertIn("已收乾淨", out)
        self.assertFalse(self.has("master"))
        self.assertTrue(self.has("listen"))  # Chrome 和分頁留給使用者
        self.assertNotIn("# remote-access:stop", self.read("scripts"))
        code, out = self.run_cli([*DOWN, "browser", "box"])
        self.assertIn("本來就沒開", out)


class BrowserMultiHostTest(ServeFixture):
    """browser 同時接多台：local_port: auto 每台各挑一個，--local-port 指定給 chrome-devtools MCP 的那個（#171）。

    真的 9222 這台的 headless 可能在用：chrome-devtools MCP 的 port（mcp_local_port）換成空的 port 代替 9222。
    """

    def setUp(self):
        super().setUp()
        import yaml
        self.mcp_port = free_port()
        services = yaml.safe_load(SERVICES.read_text())
        services["services"]["browser"]["mcp_local_port"] = self.mcp_port
        path = Path(self.tmp.name) / "services.yaml"
        path.write_text(yaml.safe_dump(services, allow_unicode=True))
        self.env["REMOTE_ACCESS_SERVICES"] = str(path)
        self.set_key("WINDOWS_MCP_AUTH_KEY", None)
        for host, cdp in (("box", "box-1111"), ("laptop", "laptop-3333")):
            st = self.base / host
            st.mkdir(exist_ok=True)
            for name, body in (("desktop", ""), ("task", ""), ("cdp-id", cdp)):
                (st / name).write_text(body)

    def saved_port(self, host):
        path = Path(self.env["HOME"]) / ".local" / "state" / "remote-access" / f"browser-{host}.json"
        return json.loads(path.read_text())["local_port"] if path.exists() else None

    def browser_rows(self):
        code, out = self.run_cli([*PS])
        self.assertEqual(code, 0, out)
        return [l.split() for l in out.splitlines() if l.startswith("browser ")], out

    def test_two_hosts_each_get_their_own_port_and_down_one_keeps_other(self):
        ports = {}
        for host, cdp in (("box", "box-1111"), ("laptop", "laptop-3333")):
            code, out = self.run_cli([*UP, "browser", host])
            self.assertEqual(code, 0, out)
            ports[host] = self.saved_port(host)
            self.assertIn(f"網址：http://127.0.0.1:{ports[host]}/json/version", out)
            self.assertIn(f"接到的是 {host} 那支", out)
            self.assertIn(f"/devtools/browser/{cdp}", out)
            # auto 的 port 不是 chrome-devtools MCP 的：說直接連、要 MCP 怎麼做
            self.assertIn(f"直接連 http://127.0.0.1:{ports[host]}", out)
            self.assertIn(f"--local-port {self.mcp_port}", out)
            self.assertEqual((self.base / host / "master").read_text(), f"127.0.0.1:{ports[host]}:127.0.0.1:9222")
        self.assertTrue(all(18000 <= p < 18100 for p in ports.values()), ports)
        self.assertNotEqual(ports["box"], ports["laptop"])
        rows, out = self.browser_rows()
        self.assertEqual(sorted(rows), [["browser", h, "ssh-forward", f"http://127.0.0.1:{ports[h]}/json/version", "-", "通過"]
                                        for h in ("box", "laptop")], out)
        code, out = self.run_cli([*DOWN, "browser", "box"])
        self.assertEqual(code, 0, out)
        self.assertIsNone(self.saved_port("box"))
        rows, out = self.browser_rows()
        self.assertEqual(rows, [["browser", "laptop", "ssh-forward", f"http://127.0.0.1:{ports['laptop']}/json/version", "-", "通過"]], out)

    def test_local_port_for_chrome_devtools_mcp(self):
        code, out = self.run_cli([*UP, "browser", "box", "--local-port", str(self.mcp_port)])
        self.assertEqual(code, 0, out)
        self.assertIn(f"網址：http://127.0.0.1:{self.mcp_port}/json/version", out)
        self.assertIn("MCP：chrome-devtools，", out)
        self.assertEqual(self.read("master"), f"127.0.0.1:{self.mcp_port}:127.0.0.1:9222")
        rows, out = self.browser_rows()
        self.assertEqual(rows, [["browser", "box", "ssh-forward", f"http://127.0.0.1:{self.mcp_port}/json/version",
                                 "chrome-devtools", "通過"]], out)
        # 重跑 up 不帶 --local-port、或帶同一個：轉發開著，照記下的報
        for extra in ([], ["--local-port", str(self.mcp_port)]):
            code, out = self.run_cli([*UP, "browser", "box", *extra])
            self.assertEqual(code, 0, out)
            self.assertIn(f"已經起好：http://127.0.0.1:{self.mcp_port}/json/version", out)
        # dry-run 也先說要 down（ssh -O check 不連那台）
        code, out = self.run_cli([*UP, "browser", "box", "--local-port", "18099", "--dry-run"])
        self.assertEqual(code, 1, out)
        self.assertIn(f"已經開在 {self.mcp_port}", out)
        # 開著時要換 port：先 down
        code, out = self.run_cli([*UP, "browser", "box", "--local-port", str(free_port())])
        self.assertEqual(code, 1, out)
        self.assertIn(f"已經開在 {self.mcp_port}", out)
        self.assertEqual(self.read("master"), f"127.0.0.1:{self.mcp_port}:127.0.0.1:9222")
        # down 之後再 up 不帶 --local-port：回到 auto
        self.run_cli([*DOWN, "browser", "box"])
        code, out = self.run_cli([*UP, "browser", "box"])
        self.assertEqual(code, 0, out)
        self.assertTrue(18000 <= self.saved_port("box") < 18100, out)

    def test_local_port_taken_says_whose_and_does_not_switch(self):
        code, out = self.run_cli([*UP, "browser", "laptop", "--local-port", str(self.mcp_port)])
        self.assertEqual(code, 0, out)
        # 假 ssh 不真的聽 port：自己佔住，當成 laptop 的轉發
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", self.mcp_port))
            taken.listen()
            code, out = self.run_cli([*UP, "browser", "box", "--local-port", str(self.mcp_port)])
        self.assertEqual(code, 1, out)
        self.assertIn(f"{os.getpid()}/python", out)
        self.assertIn("記錄裡是 up browser laptop 的轉發", out)
        self.assertIn("不自動換 port", out)
        self.assertFalse(self.has("master"))
        self.assertIsNone(self.saved_port("box"))

    def test_auto_port_fails_when_it_reaches_another_chrome(self):
        (self.base / "local-cdp.json").write_text(
            '{"webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/browser/other-2222", "User-Agent": "HeadlessChrome/142"}')
        code, out = self.run_cli([*UP, "browser", "box"])
        self.assertEqual(code, 1, out)
        self.assertIn("接到的不是 box 那支", out)
        self.assertFalse(self.has("master"))
        self.assertIsNone(self.saved_port("box"))

    def test_stale_record_with_dead_forward_goes_back_to_auto(self):
        self.run_cli([*UP, "browser", "box", "--local-port", str(self.mcp_port)])
        (self.state / "master").unlink()  # 轉發斷了，記錄留著 mcp_port
        code, out = self.run_cli([*UP, "browser", "box"])
        self.assertEqual(code, 0, out)
        self.assertTrue(18000 <= self.saved_port("box") < 18100, out)

    def test_local_port_out_of_range(self):
        code, out = self.run_cli([*UP, "browser", "box", "--local-port", "70000"])
        self.assertEqual(code, 1, out)
        self.assertIn("1–65535", out)

    def test_local_port_only_for_forward(self):
        self.set_key("WINDOWS_MCP_AUTH_KEY", SERVE_KEY)
        code, out = self.run_cli([*UP, "windows-mcp", "box", "--local-port", "18050"])
        self.assertEqual(code, 1, out)
        self.assertIn("--local-port 只用在 ssh-forward", out)


# ==========================================================================
# key init／rotate：agent 那台的固定 key（HOME 指到暫存目錄，不碰真的 auth.env）
# ==========================================================================

KEY_CMD = [sys.executable, str(ENTRY), "key"]


class KeyTest(ServeFixture):
    def setUp(self):
        super().setUp()
        self.auth_env = Path(self.env["HOME"]) / ".config" / "windows-mcp" / "auth.env"
        self.auth_env.unlink()  # key init 從沒有 auth.env（和它的資料夾）開始
        self.auth_env.parent.rmdir()
        # 只有 box 是 Windows；其他 host 的 ssh 連不上
        self.env["FAKE_ONLY_HOST"] = "box"

    def saved(self, name="WINDOWS_MCP_AUTH_KEY"):
        m = re.search(rf"^export {name}='([^']+)'$", self.auth_env.read_text(), re.M)
        return m.group(1) if m else None

    def test_init_writes_private_auth_env_without_printing_key(self):
        code, out = self.run_cli([*KEY_CMD, "init"])
        self.assertEqual(code, 0, out)
        key = self.saved()
        self.assertRegex(key, r"^[A-Za-z0-9_-]{32,}$")
        self.assertEqual(self.auth_env.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.auth_env.parent.stat().st_mode & 0o777, 0o700)
        self.assertNotIn(key, out)
        self.assertIn("不用重開 session", out)

    def test_init_does_not_overwrite_without_force(self):
        self.run_cli([*KEY_CMD, "init"])
        first = self.saved()
        code, out = self.run_cli([*KEY_CMD, "init"])
        self.assertEqual(code, 1, out)
        self.assertIn("--force", out)
        self.assertEqual(self.saved(), first)
        code, out = self.run_cli([*KEY_CMD, "init", "--force"])
        self.assertEqual(code, 0, out)
        self.assertNotEqual(self.saved(), first)

    def test_init_key_env_adds_another_variable_and_keeps_the_rest(self):
        self.run_cli([*KEY_CMD, "init"])
        first = self.saved()
        code, out = self.run_cli([*KEY_CMD, "init", "--key-env", "CLIENT_KEY"])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.saved(), first)
        self.assertRegex(self.saved("CLIENT_KEY"), r"^[A-Za-z0-9_-]{32,}$")
        self.assertNotEqual(self.saved("CLIENT_KEY"), first)

    def test_key_cannot_be_given_on_the_command_line(self):
        for action in ("init", "rotate"):
            code, out = self.run_cli([*KEY_CMD, action, "--key", "typed-key-0123456789"])
            self.assertNotEqual(code, 0, out)
        self.assertFalse(self.auth_env.exists())
        code, out = self.run_cli([*KEY_CMD, "init", "--key-env", "not a name"])
        self.assertEqual(code, 1, out)

    def test_rotate_without_key_says_to_init(self):
        code, out = self.run_cli([*KEY_CMD, "rotate"])
        self.assertEqual(code, 1, out)
        self.assertIn("key init", out)

    def up_with_saved_key(self, name="WINDOWS_MCP_AUTH_KEY"):
        self.run_cli([*KEY_CMD, "init", "--key-env", name])
        code, out = self.run_cli([*UP, "windows-mcp", "box", "--create-task", "--key-env", name])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read("config"), self.saved(name))

    def test_up_ignores_stale_env_key(self):
        # session 環境變數是 rotate 前的舊 key，auth.env 已經換新
        self.run_cli([*KEY_CMD, "init"])
        self.env["WINDOWS_MCP_AUTH_KEY"] = "stale-key-0123456789"
        code, out = self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read("config"), self.saved())

    def test_rotate_saves_new_key_and_syncs_connected_machines(self):
        self.up_with_saved_key()
        old = self.saved()
        code, out = self.run_cli([*KEY_CMD, "rotate"])
        self.assertEqual(code, 0, out)
        new = self.saved()
        self.assertNotEqual(new, old)
        self.assertEqual(self.read("config"), new)
        self.assertIn("box", out)
        self.assertIn("不用重開 session", out)
        self.assertEqual(self.auth_env.stat().st_mode & 0o777, 0o600)
        for where in (out, self.read("calls"), self.read("scripts")):
            self.assertNotIn(new, where)
            self.assertNotIn(old, where)

    def test_rotate_reads_hand_written_auth_env_without_quotes(self):
        # #154：手寫的 auth.env 沒加引號或用雙引號，rotate 照樣讀得到舊 key，寫回時改成單引號格式
        self.up_with_saved_key()
        for quote in ("", '"'):
            with self.subTest(quote=quote):
                old = self.saved()
                self.auth_env.write_text(f"export WINDOWS_MCP_AUTH_KEY={quote}{old}{quote}\n")
                code, out = self.run_cli([*KEY_CMD, "rotate"])
                self.assertEqual(code, 0, out)
                new = self.saved()
                self.assertNotEqual(new, old)
                self.assertEqual(self.read("config"), new)

    def test_rotate_leaves_machines_using_another_key_alone(self):
        self.up_with_saved_key("CLIENT_KEY")
        client = self.saved("CLIENT_KEY")
        self.run_cli([*KEY_CMD, "init"])
        code, out = self.run_cli([*KEY_CMD, "rotate"])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read("config"), client)
        self.assertEqual(self.read("scripts").count("# remote-access:start"), 1)

    def test_rotate_key_env_rotates_that_variable_only(self):
        self.run_cli([*KEY_CMD, "init"])
        main = self.saved()
        self.up_with_saved_key("CLIENT_KEY")
        client = self.saved("CLIENT_KEY")
        code, out = self.run_cli([*KEY_CMD, "rotate", "--key-env", "CLIENT_KEY"])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.saved(), main)
        self.assertNotEqual(self.saved("CLIENT_KEY"), client)
        self.assertEqual(self.read("config"), self.saved("CLIENT_KEY"))

    def test_rotate_dry_run_changes_nothing(self):
        self.up_with_saved_key()
        old = self.saved()
        code, out = self.run_cli([*KEY_CMD, "rotate", "--dry-run"])
        self.assertEqual(code, 0, out)
        self.assertIn("box", out)
        self.assertEqual(self.saved(), old)
        self.assertEqual(self.read("config"), old)

    def test_rotate_syncs_forward_machine_through_its_control_master(self):
        import yaml
        services = yaml.safe_load(SERVICES.read_text())
        services["services"]["windows-mcp"]["local_port"] = free_port()
        services["services"]["windows-mcp"]["hosts"] = {"box": {"mode": "ssh-forward"}}
        path = Path(self.tmp.name) / "services.yaml"
        path.write_text(yaml.safe_dump(services, allow_unicode=True))
        self.env["REMOTE_ACCESS_SERVICES"] = str(path)
        self.up_with_saved_key()
        code, out = self.run_cli([*KEY_CMD, "rotate"])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read("config"), self.saved())
        self.assertTrue(self.has("master"))

    def test_rotate_fails_when_a_machine_cannot_be_synced(self):
        self.up_with_saved_key()
        self.env["FAKE_NO_LISTEN"] = "1"
        code, out = self.run_cli([*KEY_CMD, "rotate"])
        self.assertEqual(code, 1, out)
        # 新 key 已經存下來：重跑 up 就能補
        self.assertIn("up windows-mcp box", out)


# ==========================================================================
# mode: herdr（Cua）：經那台 herdr 的 pane 呼叫
# ==========================================================================

class CuaTest(ServeFixture):
    def up(self):
        code, out = self.run_cli([*UP, "cua", "box"])
        self.assertEqual(code, 0, out)
        return out

    def call(self, *args):
        result = subprocess.run([sys.executable, str(ENTRY), "call", "cua", "box", *args],
                                env=self.env, capture_output=True, timeout=30)
        return result.returncode, result.stdout.decode(), result.stderr.decode()

    def reply(self, **reply):
        (self.state / "cua-reply").write_text(json.dumps(reply))

    def recorded(self):
        path = Path(self.env["HOME"]) / ".local" / "state" / "remote-access" / "connected"
        return path.read_text() if path.exists() else ""

    def test_up_twice_ps_down(self):
        self.assertIn("起好了", self.up())
        self.assertTrue((self.state / "cua" / "run.ps1").read_bytes().isascii())  # Windows PowerShell 照 Big5 讀 .ps1
        self.assertIn("已經起好", self.up())
        code, out = self.run_cli([*PS])
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"cua +box +herdr +herdr:remote-access-cua +- +在跑")
        code, out = self.run_cli([*DOWN, "cua", "box"])
        self.assertEqual(code, 0, out)
        self.assertIn("已收乾淨", out)
        self.assertFalse(self.has("daemon") or self.has("workspace") or self.has("cua"))
        self.assertEqual(self.recorded(), "")
        code, out = self.run_cli([*DOWN, "cua", "box"])
        self.assertEqual(code, 0, out)
        self.assertIn("本來就沒開", out)

    def test_driver_junction_is_checked_in_desktop_runner_not_ssh(self):
        self.up()
        scripts = (self.state / "scripts").read_text()
        self.assertNotIn(r"Programs\Cua\cua-driver\bin\cua-driver.exe", scripts)
        runner = (self.state / "cua" / "run.ps1").read_text()
        self.assertIn("missing-driver", runner)
        self.assertIn("missing-driver", scripts)
        self.assertLess(runner.index("$Mode -eq 'serve'"), runner.index("missing-driver"))

    def test_literal_local_alias_still_uses_ssh_in_both_entries(self):
        config = Path(self.env["HOME"]) / ".ssh" / "config"
        config.write_text(config.read_text().replace("Host box\n", "Host box local\n"))
        device = RA_SCRIPTS.parents[1] / "device-access" / "scripts" / "device-access"
        for entry in (ENTRY, device):
            with self.subTest(entry=entry.name):
                code, out = self.run_cli([sys.executable, str(entry), "up", "cua", "local"])
                self.assertEqual(code, 0, out)
                self.assertIn(" local ", (self.base / "local" / "calls").read_text())
                self.assertIn("cua local\n", self.recorded())
                code, out = self.run_cli([sys.executable, str(entry), "down", "cua", "local"])
                self.assertEqual(code, 0, out)

    def test_daemon_started_by_someone_else_is_borrowed_and_left_running(self):
        (self.state / "daemon").write_text("foreign")
        self.assertIn("不是這支起的", self.up())
        code, out = self.run_cli([*DOWN, "cua", "box"])
        self.assertEqual(code, 0, out)
        self.assertIn("沒有動它", out)
        self.assertEqual(self.read("daemon"), "foreign")

    def test_up_says_why_it_cannot_start_and_leaves_nothing(self):
        for error, words in (("cua-probe noherdr", "找不到 herdr"), ("cua-probe session0", "session 0"),
                             ("cua-up nocua", "沒裝 Cua"), ("cua-up elevated", "系統管理員")):
            with self.subTest(error=error):
                (self.state / "cua-error").write_text(error)
                code, out = self.run_cli([*UP, "cua", "box"])
                self.assertEqual(code, 1, out)
                self.assertIn(words, out)
                self.assertFalse(self.has("cua"))
                self.assertEqual(self.recorded(), "")

    def test_up_never_collects_windows_or_echoes_driver_errors(self):
        sentinel = "PRIVATE_WINDOW_TITLE_195"
        self.reply(code=1, out=sentinel, err=sentinel)
        code, out = self.run_cli([*UP, "cua", "box"])
        self.assertEqual(code, 1, out)
        self.assertNotIn(sentinel, out)
        self.assertNotIn("list_windows", self.read("typed"))
        self.assertFalse(self.has("workspace"))

    def test_health_summary_unknown_or_failure_is_not_ready(self):
        for value in ("PRIVATE_TITLE_195", "checks", "timeout", "limit", "stderr", "invalid"):
            with self.subTest(value=value):
                (self.state / "cua-health-result").write_text(value)
                code, out = self.run_cli([*UP, "cua", "box"])
                self.assertEqual(code, 1, out)
                self.assertNotIn("PRIVATE_TITLE_195", out)
                self.assertFalse(self.has("workspace"))
                self.assertEqual(self.recorded(), "")

    def test_up_fails_when_the_daemon_rejects_calls(self):
        self.reply(code=1, out="connection rejected")
        code, out = self.run_cli([*UP, "cua", "box"])
        self.assertEqual(code, 1, out)
        self.assertIn("health", out)
        self.assertNotIn("connection rejected", out)
        self.assertFalse(self.has("workspace"))

    def test_call_keeps_text_intact_and_out_of_command_lines(self):
        self.up()
        text = "中文 \"雙\" '單' $HOME `id` $(id) %PATH% C:\\路徑\\n; & | 😀\n第二行"
        answer = json.dumps({"tree": text * 2000}, ensure_ascii=False, indent=1)
        self.reply(out=answer)
        (self.state / "calls").unlink()
        (self.state / "scripts").unlink()
        code, out, err = self.call("set_value", json.dumps({"value": text}, ensure_ascii=False))
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, answer)
        self.assertEqual(json.loads(self.read("got")), {"value": text})
        self.assertRegex(self.read("typed").splitlines()[-1], r"^call [0-9a-f]{16} set_value$")
        self.assertNotIn("雙", self.read("calls") + self.read("scripts"))

    def test_call_without_json_sends_empty_object(self):
        self.up()
        self.assertEqual(self.call("list_windows")[0], 0)
        self.assertEqual(self.read("got"), "{}")

    def test_call_tool_error_goes_to_stderr(self):
        self.up()
        for reply in ({"out": "找不到視窗"}, {"out": "", "err": "找不到視窗"}):
            self.reply(code=64, **reply)
            self.assertEqual(self.call("click"), (1, "", "找不到視窗\n"))

    def test_call_says_unknown_when_ssh_drops_after_the_tool_ran(self):
        self.up()
        self.env["FAKE_CUA_DROP"] = "1"
        code, out, err = self.call("click", '{"pid": 1}')
        self.assertEqual((code, out), (1, ""))
        self.assertEqual(self.read("got"), '{"pid": 1}')
        self.assertIn("不知道有沒有執行：先重讀畫面，不要直接重送", err)

    def test_call_that_never_ran_does_not_say_unknown(self):
        self.up()
        (self.state / "cua-error").write_text("cua-call notrun")
        self.assertNotIn("不知道有沒有執行", self.call("click")[2])

    def test_commands_fit_in_cmd_exe(self):
        # sshd 用 cmd.exe /c 跑，上限 8191 字元
        self.up()
        self.call("t" * 64, "{}", "--screenshot", str(Path(self.tmp.name) / "s.png"))
        self.run_cli([*DOWN, "cua", "box"])
        for action in ("probe", "up", "health", "call", "down"):
            self.assertIn(f"# remote-access:cua-{action}\n", self.read("scripts"))
        lengths = [len(l.split(" box ", 1)[1]) for l in self.read("calls").splitlines() if " powershell " in l]
        self.assertLess(max(lengths), 7900)

    def test_call_checks_screenshot_folder_before_running(self):
        self.up()
        before = self.read("calls")
        code, out, err = self.call("click", "{}", "--screenshot", str(Path(self.tmp.name) / "nope" / "s.png"))
        self.assertEqual((code, out), (1, ""))
        self.assertIn("資料夾要先存在", err)
        self.assertEqual(self.read("calls"), before)

    def test_call_saves_screenshot(self):
        self.up()
        shot = Path(self.tmp.name) / "shot.png"
        self.reply(png="PNG")
        self.assertEqual(self.call("get_window_state", "{}", "--screenshot", str(shot))[0], 0)
        self.assertEqual(shot.read_text(), "PNG")
        self.assertTrue(self.read("typed").splitlines()[-1].endswith(" -Shot"))

    def test_call_refuses_bad_input_before_touching_the_host(self):
        code, _, err = self.call("list_windows")
        self.assertEqual(code, 1)
        self.assertIn("up cua box", err)
        self.assertFalse(self.has("calls"))
        self.up()
        before = self.read("calls")
        for args, words in ((["x; calc"], "tool 名稱"), (["click", "{oops"], "不是 JSON"), (["click", "[1]"], "JSON object")):
            code, out, err = self.call(*args)
            self.assertEqual((code, out), (1, ""))
            self.assertIn(words, err)
        self.assertEqual(self.read("calls"), before)


if __name__ == "__main__":
    unittest.main()

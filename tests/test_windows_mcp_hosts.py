"""windows-mcp-hosts 的 up、down、ps、key：服務起、收、查，key 產生與換新。

ssh、sftp、tailscale、curl 換成 PATH 上的假指令（見 FAKE_*），不連真的機器。
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WIN_SCRIPTS = ROOT / "skills" / "windows-sop" / "scripts"
ENTRY = WIN_SCRIPTS / "windows-mcp-hosts"
HOST = "box.tail123.ts.net"
PUBLIC_IP = "203.0.113.7"
KEY = "s3cret-key"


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
# 測試握手：只在 test 建了 hold 時擋住這台的 SSH；不靠 sleep 猜另一台是否已進入。
# -G 不擋；ControlMaster check 與 PowerShell 都會經過。watchdog 只避免 fixture 永久等待。
if os.environ.get("FAKE_SSH_GATES"):
    import time
    gate = Path(os.environ["FAKE_SSH_GATES"]) / host
    if (gate / "hold").exists():
        (gate / "entered").write_text(str(os.getpid()))
        deadline = time.monotonic() + 10
        while (gate / "hold").exists():
            if time.monotonic() >= deadline:
                (gate / "expired").touch()
                sys.exit(124)
            time.sleep(0.01)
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
        # 一筆 MCP 接所有機器（windows-mcp-hosts mcp），印名稱和要帶的 host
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
        self.assertIn("windows-mcp-hosts key init", out)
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
        skill = Path(self.tmp.name) / "windows-sop"
        shutil.copytree(WIN_SCRIPTS.parent, skill)
        import yaml
        services = yaml.safe_load(self.services_file.read_text())
        services["services"]["windows-mcp"]["hosts"] = {
            "client-box": {"start": [{"task": {"name": "remote-access-windows-mcp", "keep": False}}]}}
        self.services_file.write_text(yaml.safe_dump(services, allow_unicode=True))
        with open(Path(self.env["HOME"]) / ".ssh" / "config", "a") as f:
            f.write("\nHost client-box\n  HostName client-box.tail123.ts.net\n")
        entry = [sys.executable, str(skill / "scripts" / "windows-mcp-hosts")]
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

SERVICES = WIN_SCRIPTS.parent / "services.example.yaml"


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

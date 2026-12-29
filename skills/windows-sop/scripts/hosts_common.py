"""windows-mcp-hosts 各子命令（up、key）共用的部分：輸出、跑指令、驗證服務開著。

不包 Funnel、quick tunnel（ADR 0009；那兩個用官方的 tailscale funnel／cloudflared tunnel）。
不是可以直接跑的腳本。入口用 `Path(__file__).resolve().parent` 把這個目錄加進 sys.path 再 import，
skillshare sync 成 symlink 時也找得到。

環境變數：
  EXPOSE_PORT_PROBE_INTERVAL   等服務生效時每次重試間隔秒數，預設 3（測試設 0）
"""
import os
import subprocess
import tempfile
import time

PROBE_TRIES = 10


def say(msg):
    print(msg, flush=True)


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def probe(url, curl_args, header_file=None):
    """打一次 url，回 HTTP 狀態碼字串（連不上回 000）。"""
    cmd = ["curl", "-s", "-m", "30", "-o", "/dev/null", "-w", "%{http_code}"]
    cmd += [*curl_args, url]
    if header_file:
        cmd += ["-H", f"@{header_file}"]
    return run(cmd).stdout.strip() or "000"


def verify(args, base_url):
    """打 base_url + args.path：不帶驗證要回 args.expect_without，帶了要回 args.expect_with。

    驗證 header 由 args.auth_header_cmd 印出，寫進只有自己讀得到的暫存檔再用 `curl -H @檔案` 帶，
    不會出現在 curl 的參數裡。網址是 tailnet 內的 serve 或本機轉發，照本機 DNS 打。
    """
    url = base_url.rstrip("/") + args.path
    interval = float(os.environ.get("EXPOSE_PORT_PROBE_INTERVAL", "3"))
    header = run(["bash", "-c", args.auth_header_cmd])
    if header.returncode != 0 or not header.stdout.strip():
        say("--auth-header-cmd 沒印出 header")
        return False
    fd, header_file = tempfile.mkstemp(prefix="remote-access-")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(header.stdout.strip().splitlines()[0] + "\n")
        # 服務剛開要幾秒才通，等到不帶驗證的回應符合預期
        for i in range(PROBE_TRIES):
            without = probe(url, args.curl_args)
            if without == args.expect_without:
                break
            if i < PROBE_TRIES - 1:
                time.sleep(interval)
        with_auth = probe(url, args.curl_args, header_file)
    finally:
        os.unlink(header_file)
    say(f"驗證：不帶驗證={without}（要 {args.expect_without}），帶驗證={with_auth}（要 {args.expect_with}）")
    return without == args.expect_without and with_auth == args.expect_with

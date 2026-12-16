"""remote-access mcp：一個 MCP 入口，工具帶 host 轉發到 up 過的機器。

用真的 MCP client（mcp 套件）經 stdio 連 `remote-access mcp windows-mcp`，所以 initialize、tools/list、tools/call
都走真的協定。上游換成假的 MCP server（FAKE_UPSTREAM，streamable HTTP 帶 key 檢查，或 stdio）；
ssh、curl 沿用 test_remote_access 的假指令。forward 的機器用 fake_up 直接寫 up 會留下的記錄
（connected、<服務>-<host>.json、假 ssh 的 master 檔），再把假 server 開在記下的本機 port 上，當成 ssh 轉過來的。
"""
import base64
import json
import os
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path

import anyio
import yaml
from mcp import Client, StdioServerParameters

from test_remote_access import ENTRY, SERVE_KEY, SERVICES, UP, DOWN, PS, ServeFixture, free_port

MCP_CMD = [sys.executable, str(ENTRY), "mcp", "windows-mcp"]

# 假的 windows-mcp：whoami 回自己的名字、Screenshot 回 image、slow 等幾秒、crash 直接結束；HTTP 時沒帶對的 key 回 401
FAKE_UPSTREAM = r'''
import base64, sys
import anyio
from mcp.server.mcpserver import MCPServer
from mcp_types import ImageContent

name, port = sys.argv[1], sys.argv[2]
key = sys.argv[3] if len(sys.argv) > 3 else ""
app = MCPServer(name)

@app.tool()
def whoami() -> str:
    return name

@app.tool()
def Screenshot() -> ImageContent:
    return ImageContent(type="image", data=base64.b64encode(b"\x89PNG" + name.encode()).decode(), mime_type="image/png")

@app.tool()
async def slow(seconds: float) -> str:
    await anyio.sleep(seconds)
    return name

@app.tool()
def big_screenshot() -> ImageContent:
    import random
    data = random.Random(name).randbytes(3 * 1024 * 1024)
    return ImageContent(type="image", data=base64.b64encode(data).decode(), mime_type="image/png")

@app.tool()
def crash() -> str:
    import os
    os._exit(1)

if port == "stdio":
    app.run("stdio")
else:
    import uvicorn
    inner = app.streamable_http_app()
    async def asgi(scope, receive, send):
        if scope["type"] == "http" and dict(scope["headers"]).get(b"authorization", b"").decode() != f"Bearer {key}":
            await send({"type": "http.response.start", "status": 401, "headers": []})
            await send({"type": "http.response.body", "body": b""})
            return
        await inner(scope, receive, send)
    uvicorn.run(asgi, host="127.0.0.1", port=int(port), log_level="warning")
'''


def png(name):
    return base64.b64encode(b"\x89PNG" + name.encode()).decode()


class McpTest(ServeFixture):
    def setUp(self):
        super().setUp()
        root = Path(self.tmp.name)
        self.upstream = root / "fake_upstream.py"
        self.upstream.write_text(FAKE_UPSTREAM)
        # 本機 stdio：每起一次記一行，看得出 stdio 有沒有留著重用
        self.local = root / "windows-mcp-stdio"
        self.local.write_text(f'#!/usr/bin/env bash\necho x >> "{root}/local-starts"\n'
                              f'exec "{sys.executable}" "{self.upstream}" local-desktop stdio\n')
        self.local.chmod(0o755)
        services = yaml.safe_load(SERVICES.read_text())
        svc = services["services"]["windows-mcp"]
        self.assertEqual((svc["local_port"], svc["mcp"]), ("auto", "windows-mcp"))
        svc["proxy"]["local_stdio"] = str(self.local)  # 絕對路徑蓋掉從 skills/ 算起的
        svc["hosts"] = {h: {"mode": "ssh-forward"} for h in ("box", "laptop", "other-box")}
        path = root / "services.yaml"
        path.write_text(yaml.safe_dump(services, allow_unicode=True))
        self.env.update(REMOTE_ACCESS_SERVICES=str(path), REMOTE_ACCESS_MCP_TTL="0", REMOTE_ACCESS_PROBE_TIMEOUT="3")
        self.ra_state = Path(self.env["HOME"]) / ".local" / "state" / "remote-access"
        self.ra_state.mkdir(parents=True)
        self.servers = []

    def tearDown(self):
        for p in self.servers:
            p.kill()
            p.wait()

    def start_upstream(self, name, port):
        p = subprocess.Popen([sys.executable, str(self.upstream), name, str(port), SERVE_KEY],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.servers.append(p)
        for _ in range(100):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    return p
            time.sleep(0.1)
        self.fail(f"假 server {name} 沒起來")

    def fake_up(self, host, serve=True):
        """寫下 up 成功會留的記錄；serve=True 時在記下的 port 起假 server（ssh 轉發開著）。"""
        port = free_port()
        with open(self.ra_state / "connected", "a") as f:
            f.write(f"windows-mcp {host}\n")
        (self.ra_state / f"windows-mcp-{host}.json").write_text(json.dumps({"local_port": port, "key_env": "WINDOWS_MCP_AUTH_KEY"}))
        if serve:
            (self.base / host).mkdir(exist_ok=True)
            (self.base / host / "master").write_text("")
            self.start_upstream(host, port)
        return port

    def mcp(self, fn):
        """開一個 MCP client 經 stdio 連 remote-access mcp windows-mcp，跑 fn(client)。"""
        async def main():
            async with Client(StdioServerParameters(command=MCP_CMD[0], args=MCP_CMD[1:], env=self.env),
                              mode="legacy", cache=None) as c:
                return await fn(c)
        return anyio.run(main)

    def call(self, name, **args):
        return self.mcp(lambda c: c.call_tool(name, args))

    def text(self, result):
        return "\n".join(getattr(c, "text", "") for c in result.content)

    def test_two_hosts_answer_for_themselves_even_concurrently(self):
        self.fake_up("box")
        self.fake_up("laptop")

        async def both(c):
            tools = {t.name: t for t in (await c.list_tools()).tools}
            out = {}
            start = time.monotonic()
            async with anyio.create_task_group() as tg:
                for h in ("box", "laptop"):
                    async def one(h=h):
                        out[h] = await c.call_tool("slow", {"seconds": 1.5, "host": h})
                    tg.start_soon(one)
            return tools, out, time.monotonic() - start

        tools, out, took = self.mcp(both)
        self.assertEqual(sorted(tools), ["Screenshot", "big_screenshot", "crash", "list_hosts", "slow", "whoami"])
        self.assertIn("host", tools["whoami"].input_schema["properties"])
        self.assertIn("seconds", tools["slow"].input_schema["properties"])
        self.assertEqual({h: self.text(r) for h, r in out.items()}, {"box": "box", "laptop": "laptop"})
        self.assertLess(took, 2.8)  # 兩台同時跑，不是一台等一台（一台等一台要 3 秒以上）
        self.assertEqual(self.text(self.call("whoami", host="laptop")), "laptop")

    def test_offline_host_fails_alone(self):
        self.fake_up("box")
        self.fake_up("laptop", serve=False)  # 記錄在，轉發沒開、ssh 也連不上（關機）
        self.env["FAKE_ONLY_HOST"] = "box"

        async def run(c):
            return [await c.call_tool("whoami", a) for a in ({"host": "laptop"}, {"host": "box"}, {})]

        laptop, box, default = self.mcp(run)
        self.assertTrue(laptop.is_error)
        self.assertIn("laptop：ssh 連不上", self.text(laptop))
        self.assertIn("remote-access up windows-mcp laptop", self.text(laptop))
        self.assertEqual((box.is_error, self.text(box)), (False, "box"))
        self.assertEqual(self.text(default), "box")  # 只剩一台能用：不填 host 就是它

    def assert_host_independence(self, healthy_delay=0):
        self.fake_up("box")
        self.fake_up("laptop", serve=False)
        gates = Path(self.tmp.name) / "ssh-gates"
        gates.mkdir()
        self.env["FAKE_SSH_GATES"] = str(gates)

        async def entered(host):
            while not (gates / host / "entered").exists():
                await anyio.sleep(0.01)

        async def run(c):
            # 外層 watchdog 只防無限等候；通過條件是協定狀態，不是幾秒內跑完。
            with anyio.fail_after(20):
                await c.list_tools()  # Client 的 schema 預取先做完，再啟用 gate
                for host in ("laptop", "box"):
                    (gates / host).mkdir()
                    (gates / host / "hold").touch()
                done = {host: anyio.Event() for host in ("laptop", "box")}
                answers = {}

                async def one(host):
                    answers[host] = await c.call_tool("whoami", {"host": host})
                    done[host].set()

                async with anyio.create_task_group() as tg:
                    try:
                        tg.start_soon(one, "laptop")
                        await entered("laptop")  # 已卡在真實 Proxy.pick／guarded 之內
                        tg.start_soon(one, "box")
                        await entered("box")
                        # 可控 fixture 延遲：模擬健康 host 的啟動／排程成本超過舊 2s 門檻。
                        await anyio.sleep(healthy_delay)
                        (gates / "box" / "hold").unlink()
                        await done["box"].wait()
                        self.assertFalse(answers["box"].is_error, self.text(answers["box"]))
                        self.assertEqual(self.text(answers["box"]), "box")
                        self.assertFalse(done["laptop"].is_set(), "laptop 尚未釋放，box 就應完成")
                        self.assertTrue((gates / "laptop" / "hold").exists())
                        for host in ("laptop", "box"):
                            self.assertFalse((gates / host / "expired").exists(), f"{host} fixture watchdog 到期")
                    finally:
                        # assertion／watchdog 失敗也先解開 fake SSH，才離開 task group。
                        for host in ("laptop", "box"):
                            (gates / host / "hold").unlink(missing_ok=True)
                return answers

        answers = self.mcp(run)
        self.assertTrue(answers["laptop"].is_error, self.text(answers["laptop"]))

    def test_hung_host_does_not_hold_up_calls_to_another(self):
        self.assert_host_independence()

    def test_hung_host_does_not_hold_up_a_slow_healthy_host(self):
        self.assert_host_independence(healthy_delay=2.1)

    def test_hung_host_probe_timeout_is_reported(self):
        self.fake_up("box")
        self.fake_up("laptop", serve=False)
        self.env["FAKE_HANG_HOST"] = "laptop"

        async def run(c):
            with anyio.fail_after(20):
                await c.list_tools()
                return await c.call_tool("whoami", {"host": "laptop"})

        result = self.mcp(run)
        self.assertTrue(result.is_error)
        self.assertIn("逾時", self.text(result))

    def test_host_whose_server_died_fails_and_proxy_keeps_running(self):
        self.fake_up("box")
        dead = self.servers[0]

        async def run(c):
            first = await c.call_tool("whoami", {"host": "box"})
            dead.kill()
            dead.wait()
            return first, await c.call_tool("whoami", {"host": "box"}), await c.call_tool("list_hosts", {})

        first, second, hosts = self.mcp(run)
        self.assertEqual(self.text(first), "box")
        self.assertTrue(second.is_error)
        self.assertIn("box（ssh-forward）呼叫 whoami 失敗", self.text(second))
        self.assertIn("box", self.text(hosts))

    def test_host_left_out(self):
        result = self.call("whoami")
        self.assertTrue(result.is_error)
        self.assertIn("沒有能用的 host：先跑 remote-access up windows-mcp <host>", self.text(result))
        self.fake_up("box")
        self.assertEqual(self.text(self.call("whoami")), "box")
        self.fake_up("laptop")
        result = self.call("whoami")
        self.assertTrue(result.is_error)
        self.assertIn("有 2 台能用，帶 host 參數指定：box、laptop", self.text(result))

    def test_host_not_up_or_unknown_says_what_to_do(self):
        self.fake_up("box")

        async def run(c):
            return [await c.call_tool("whoami", {"host": h}) for h in ("other-box", "nope")]

        not_up, unknown = self.mcp(run)
        self.assertIn("other-box 還沒 up：先跑 remote-access up windows-mcp other-box", self.text(not_up))
        self.assertIn("不認得的 host：nope", self.text(unknown))
        self.assertTrue(not_up.is_error and unknown.is_error)

    def test_screenshot_image_comes_back_as_image(self):
        self.fake_up("box")
        result = self.call("Screenshot", host="box")
        self.assertEqual([(c.type, c.data, c.mime_type) for c in result.content], [("image", png("box"), "image/png")])

    def test_screenshot_over_1_mib_comes_back_whole(self):
        # mcp 預設一個 SSE event 只收 1 MiB：3 MiB 的圖（base64 後約 4 MiB）也要原樣回來
        import random
        self.fake_up("box")
        result = self.call("big_screenshot", host="box")
        self.assertFalse(result.is_error, self.text(result))
        self.assertEqual(base64.b64decode(result.content[0].data), random.Random("box").randbytes(3 * 1024 * 1024))

    def test_wrong_key_fails_that_call(self):
        self.fake_up("box")
        self.set_key("WINDOWS_MCP_AUTH_KEY", "another-key-0123456789")
        result = self.call("whoami", host="box")
        self.assertTrue(result.is_error)
        self.assertIn("box（ssh-forward）呼叫 whoami 失敗：Server returned an error response", self.text(result))
        self.assertIn("key 不對也會這樣", self.text(result))

    def test_key_is_read_from_auth_env_not_env(self):
        # rotate 後 session 環境變數還是舊 key（fixture 放的錯值），auth.env 已經是新的
        self.fake_up("box")
        self.assertEqual(self.text(self.call("whoami", host="box")), "box")

    def test_no_key_in_auth_env_says_so(self):
        self.fake_up("box")
        self.set_key("WINDOWS_MCP_AUTH_KEY", None)
        self.env["WINDOWS_MCP_AUTH_KEY"] = SERVE_KEY  # 環境變數有對的也不用
        result = self.call("whoami", host="box")
        self.assertTrue(result.is_error)
        self.assertIn("auth.env 沒有 WINDOWS_MCP_AUTH_KEY", self.text(result))

    def test_tool_list_uses_cache_when_nothing_is_up(self):
        names = lambda: sorted(t.name for t in self.mcp(lambda c: c.list_tools()).tools)
        self.assertEqual(names(), ["list_hosts"])  # 沒有快取：只有 list_hosts
        self.fake_up("box")
        self.assertEqual(names(), ["Screenshot", "big_screenshot", "crash", "list_hosts", "slow", "whoami"])
        self.assertTrue((self.ra_state / "mcp-tools-windows-mcp.json").exists())
        for p in self.servers:
            p.kill()
        (self.base / "box" / "master").unlink()
        self.env["FAKE_ONLY_HOST"] = "nobody"
        self.assertEqual(names(), ["Screenshot", "big_screenshot", "crash", "list_hosts", "slow", "whoami"])  # 都不在：用快取

    def test_agent_on_that_windows_uses_local_stdio_once(self):
        ps = self.bin / "powershell.exe"
        ps.write_text("#!/bin/sh\nexit 0\n")
        ps.chmod(0o755)
        self.env["FAKE_LOCAL_HOST"] = "laptop"
        self.fake_up("box")

        async def run(c):
            tools = (await c.list_tools()).tools
            return tools, [await c.call_tool("whoami", {"host": "laptop"}) for _ in range(2)], \
                await c.call_tool("Screenshot", {"host": "laptop"}), await c.call_tool("list_hosts", {})

        tools, calls, shot, hosts = self.mcp(run)
        self.assertIn("whoami", [t.name for t in tools])
        self.assertEqual([self.text(r) for r in calls], ["local-desktop"] * 2)
        self.assertEqual(shot.content[0].data, png("local-desktop"))
        self.assertEqual((Path(self.tmp.name) / "local-starts").read_text().count("x"), 1)  # stdio 留著重用
        self.assertRegex(self.text(hosts), r"laptop\s+local")
        self.assertRegex(self.text(hosts), r"box\s+ssh-forward")
        # 本機加一台 up 的：不填 host 就不知道是哪台
        self.assertIn("有 2 台能用", self.text(self.call("whoami")))

    def test_local_stdio_that_died_is_started_again(self):
        ps = self.bin / "powershell.exe"
        ps.write_text("#!/bin/sh\nexit 0\n")
        ps.chmod(0o755)
        self.env["FAKE_LOCAL_HOST"] = "laptop"

        async def run(c):
            return await c.call_tool("crash", {}), await c.call_tool("whoami", {})

        crashed, again = self.mcp(run)
        self.assertTrue(crashed.is_error)
        self.assertIn("laptop（local）呼叫 crash 失敗", self.text(crashed))
        self.assertEqual(self.text(again), "local-desktop")
        self.assertEqual((Path(self.tmp.name) / "local-starts").read_text().count("x"), 2)

    def test_list_hosts_shows_mode_and_port(self):
        port = self.fake_up("box")
        text = self.text(self.call("list_hosts"))
        self.assertRegex(text, rf"box\s+ssh-forward\s+http://127\.0\.0\.1:{port}/mcp")

    def test_service_without_proxy_is_refused(self):
        code, out = self.run_cli([sys.executable, str(ENTRY), "mcp", "browser"])
        self.assertEqual(code, 1, out)
        self.assertIn("browser 不能用 remote-access mcp", out)
        self.assertIn("windows-mcp", out)


class AutoPortTest(ServeFixture):
    """forward 的 local_port: auto：up 從 18000–18099 挑沒被佔的，ps 列出來，down 收掉記錄。"""

    def setUp(self):
        super().setUp()
        services = yaml.safe_load(SERVICES.read_text())
        services["services"]["windows-mcp"]["hosts"] = {"box": {"mode": "ssh-forward"}}
        path = Path(self.tmp.name) / "services.yaml"
        path.write_text(yaml.safe_dump(services, allow_unicode=True))
        self.env["REMOTE_ACCESS_SERVICES"] = str(path)
        self.saved = Path(self.env["HOME"]) / ".local" / "state" / "remote-access" / "windows-mcp-box.json"

    def first_free(self):
        for port in range(18000, 18100):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) != 0:
                    return port
        self.skipTest("18000–18099 這台都被佔了")

    def test_up_skips_taken_port_and_ps_lists_the_one_it_picked(self):
        taken_port = self.first_free()
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", taken_port))
            taken.listen()
            code, out = self.run_cli([*UP, "windows-mcp", "box", "--create-task"])
        self.assertEqual(code, 0, out)
        port = json.loads(self.saved.read_text())["local_port"]
        self.assertTrue(18000 <= port < 18100 and port != taken_port, port)
        self.assertEqual(self.read("master"), f"127.0.0.1:{port}:127.0.0.1:8000")
        self.assertIn(f"網址：http://127.0.0.1:{port}/mcp", out)
        self.assertIn("MCP：windows-mcp，工具帶 host: box", out)
        rows, out = self.ps_rows()
        self.assertEqual(rows, [["windows-mcp", "box", "ssh-forward", f"http://127.0.0.1:{port}/mcp", "windows-mcp", "通過"]], out)
        # 重跑 up：轉發開著，用記下的那個，不重挑
        code, out = self.run_cli([*UP, "windows-mcp", "box"])
        self.assertIn(f"已經起好：http://127.0.0.1:{port}/mcp", out)
        code, out = self.run_cli([*DOWN, "windows-mcp", "box"])
        self.assertEqual(code, 0, out)
        self.assertFalse(self.saved.exists())


if __name__ == "__main__":
    unittest.main()

"""一個 MCP 入口（stdio）接所有 up 過的機器：工具帶 host 參數，呼叫時才查那台在哪、轉發過去。

  remote-access mcp <服務>

mcp.yaml 寫 `{command: remote-access, args: [mcp, <服務>]}`，client 用時才帶起來。<服務> 要在 services.yaml 有 proxy。
新增一台只要 `remote-access up <服務> <host>`，不改 mcp.yaml、不重開 session。

- 工具：上游的工具各多一個 host 參數（ssh config 的 Host），另外加 list_hosts（同 ps，再加 agent 這台本身）。
  有一台能用就拿它的 tools/list，存到 ~/.local/state/remote-access/mcp-tools-<服務>.json；都不能用時用這份，
  連這份都沒有就只有 list_hosts，第一次 up 後在 session 裡 /mcp 重連一次。
- 找機器：每次呼叫照 ps 的查法即時查（結果留 REMOTE_ACCESS_MCP_TTL 秒），只查 up 過的。
  host 沒填時剛好一台能用就用它，不然回錯誤列出能用的。連不上、沒在跑只讓那次呼叫失敗。
- agent 這台就是 host 那台 Windows 的 WSL（ssh config 的 HostName 第一段跟 hostname 一樣，又有 powershell.exe）時，
  不用 up，直接跑 proxy.local_stdio（windows-mcp-stdio），這支 stdio 留著給後面的呼叫用。
- 轉發到 serve、forward 的網址 + verify.path，key 從 up 時用的環境變數讀（沒記就用 services.yaml 的 key.env）。
  每次呼叫重連一次上游，回的內容（含截圖的 image）原樣轉回。

依賴（mcp、PyYAML）沒裝時經 `uv run --with` 帶起來，版本釘在 REQUIREMENTS。

環境變數：
  REMOTE_ACCESS_MCP_TTL  找機器的結果留幾秒，預設 10（測試設 0）
"""
import argparse
import contextlib
import io
import json
import os
import shutil
import socket
import sys
import threading
import time
from pathlib import Path

import remote_access_service as ras

REQUIREMENTS = ["mcp==2.3.0", "PyYAML==6.0.2"]
SKILLS_DIR = Path(__file__).resolve().parents[2]
LIST_HOSTS = "list_hosts"
HOST_PROP = {"type": "string", "description": "要操作哪台：ssh config 的 Host（list_hosts 列出能用的）。只有一台能用時可以不填"}


class ToolError(Exception):
    pass


def leaf(e):
    """anyio 的 task group 把錯誤包成好幾層 ExceptionGroup：只留最裡面那個。"""
    while isinstance(e, BaseExceptionGroup) and e.exceptions:
        e = e.exceptions[0]
    return str(e) or repr(e)


def main(argv, prog):
    parser = argparse.ArgumentParser(prog=prog, description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split("\n\n", 1)[1])
    parser.add_argument("service", help="services.yaml 裡有 proxy 的服務名稱")
    args = parser.parse_args(argv)
    try:
        import mcp  # noqa: F401
        import yaml  # noqa: F401
    except ImportError:
        reexec(argv)
    svc = ras.load_services().get(args.service)
    if not svc or "proxy" not in svc:
        ras.die(f"{args.service} 不能用 remote-access mcp：services.yaml 裡有 proxy 的才行"
                f"（{'、'.join(n for n, s in ras.load_services().items() if 'proxy' in s) or '現在沒有'}）")
    import anyio
    anyio.run(serve, Proxy(args.service, svc))


def reexec(argv):
    """mcp 沒裝：經 uv 帶著釘好的版本重跑自己。uv 由 dotfiles 勾 agent-config 時裝。"""
    uv = shutil.which("uv") or str(Path.home() / ".local" / "share" / "mise" / "shims" / "uv")
    if os.environ.get("REMOTE_ACCESS_MCP_REEXEC") or not Path(uv).exists():
        ras.die("remote-access mcp 要 Python 套件 mcp：找不到 uv（dotfiles 勾 agent-config 會裝），"
                f"或自己裝 {' '.join(REQUIREMENTS)}")
    entry = str(Path(__file__).resolve().parent / "remote-access")
    with_args = [a for r in REQUIREMENTS for a in ("--with", r)]
    os.environ["REMOTE_ACCESS_MCP_REEXEC"] = "1"
    # leaf() 用 BaseExceptionGroup：3.11 起才有
    os.execv(uv, [uv, "run", "-q", "--no-project", "--python", ">=3.11", *with_args, "python3", entry, "mcp", *argv])


# ==========================================================================
# 找機器：同步的，在 thread 裡跑。ras 的函式出錯時 say + sys.exit，這裡收成 ToolError
# ==========================================================================

class Proxy:
    def __init__(self, service, svc):
        self.service = service
        self.local_cmd = str(SKILLS_DIR / svc["proxy"]["local_stdio"]) if svc["proxy"].get("local_stdio") else ""
        self.lock = threading.Lock()
        self.cache = {}
        self.ttl = float(os.environ.get("REMOTE_ACCESS_MCP_TTL", "10"))
        self.tools_file = ras.state_dir() / f"mcp-tools-{service}.json"
        self.local_client = None
        self.local_scope = None

    def guarded(self, fn, *args):
        """一次只跑一個（die 的訊息從 stdout 收），結果留 ttl 秒；die 變成 ToolError。"""
        key = (fn.__name__, *args)
        with self.lock:
            hit = self.cache.get(key)
            if hit and time.monotonic() - hit[0] < self.ttl:
                return hit[1]
            out = io.StringIO()
            try:
                with contextlib.redirect_stdout(out):
                    value = fn(*args)
            except SystemExit:
                raise ToolError(out.getvalue().strip() or "查不到") from None
            except Exception as e:  # ssh config 讀不到這類：只讓這次呼叫失敗
                raise ToolError(f"查機器時出錯：{e!r}") from None
            self.cache[key] = (time.monotonic(), value)
            return value

    def forget(self):
        with self.lock:
            self.cache.clear()

    def local_hosts(self):
        """agent 這台就是那台 Windows（WSL）時，ssh config 裡指到它的 Host。"""
        if not self.local_cmd or not shutil.which("powershell.exe"):
            return []
        me = socket.gethostname().split(".")[0].lower()
        return [h for h in ras.ssh_hosts() if ras.ssh_hostname(h).split(".")[0].lower() == me]

    def target(self, row):
        name, host, svc, base, _ = row
        key_env = ras.saved(name, host).get("key_env") or (svc.get("key") or {}).get("env")
        return {"host": host, "mode": svc["mode"], "url": base + svc["verify"].get("path", "/"), "key_env": key_env}

    def discover(self, host=None):
        """回 ({host: 上游}, {host: 不能用的原因})。給了 host 只查那台。"""
        local = self.local_hosts()
        if host and host in local:
            return {host: {"host": host, "mode": "local"}}, {}
        if host:
            if host not in ras.ssh_hosts():
                return {}, {host: f"不認得的 host：{host}（ssh config 的 Host）"}
            # 同一台有好幾個 Host 名稱（desktop、henry-desktop）：照 HostName 對 up 過的
            same = ras.ssh_hostname(host)
            ups = [h for s, h in ras.recorded() if s == self.service and (h == host or ras.ssh_hostname(h) == same)]
            if not ups:
                return {}, {host: f"{host} 還沒 up：先跑 remote-access up {self.service} {host}"}
            rows = ras.running(self.service, ups[0])
            if not rows:
                return {}, {host: f"{host} 沒在跑：重跑 remote-access up {self.service} {host}"}
        else:
            rows = ras.running(self.service)
        avail = {local[0]: {"host": local[0], "mode": "local"}} if local and not host else {}
        down = {}
        for row in rows:
            if row[1] in local:  # agent 這台自己也 up 過：走本機那條
                continue
            name = host or row[1]
            if row[4]:
                down[name] = f"{name}：{row[4]}（重跑 remote-access up {self.service} {row[1]}，不用了就 down）"
            else:
                avail[name] = {**self.target(row), "host": name}
        return avail, down

    def pick(self, host):
        avail, down = self.guarded(self.discover, host)
        if host:
            if host in avail:
                return avail[host]
            raise ToolError(down.get(host) or f"{host} 不能用")
        if len(avail) == 1:
            return next(iter(avail.values()))
        if avail:
            raise ToolError(f"有 {len(avail)} 台能用，帶 host 參數指定：{'、'.join(avail)}")
        raise ToolError("沒有能用的 host：先跑 remote-access up " + self.service + " <host>"
                        + "".join(f"\n- {why}" for why in down.values()))

    def hosts_text(self):
        local = self.local_hosts()
        rows = [(h, "local", "stdio（agent 就在這台）", "-") for h in local[:1]]
        rows += [(r[1], r[2], r[3], r[5]) for r in ras.ps_rows(self.service)]
        if not rows:
            return f"沒有能用的 host：先跑 remote-access up {self.service} <host>"
        return "\n".join(ras.table([("host", "mode", "網址或本機 port", "驗證"), *rows]))


# ==========================================================================
# MCP server：async
# ==========================================================================

async def serve(proxy):
    import anyio
    import mcp_types as types
    from mcp.server.lowlevel import Server
    from mcp.server.stdio import stdio_server

    def error(msg):
        return types.CallToolResult(content=[types.TextContent(type="text", text=msg)], is_error=True)

    list_hosts = types.Tool(name=LIST_HOSTS, description="列出能用的 host（ssh config 的 Host）：mode、網址或本機 port、驗證過沒。"
                            "新的一台用 remote-access up 起好後就會出現", input_schema={"type": "object", "properties": {}})

    async def on_list_tools(ctx, params):
        tools = []
        try:
            avail, _ = await anyio.to_thread.run_sync(proxy.guarded, proxy.discover)
        except ToolError:
            avail = {}
        for target in avail.values():
            try:
                tools = (await upstream(target, lambda c: c.list_tools())).tools
            except Exception as e:  # 這台不行換下一台
                print(f"remote-access mcp：{target['host']} 的 tools/list 失敗：{leaf(e)}", file=sys.stderr)
                continue
            proxy.tools_file.write_text(json.dumps([t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in tools]))
            break
        else:
            with contextlib.suppress(OSError, ValueError):
                tools = [types.Tool.model_validate(t) for t in json.loads(proxy.tools_file.read_text())]
        return types.ListToolsResult(tools=[list_hosts, *map(with_host, tools)])

    def with_host(tool):
        schema = dict(tool.input_schema)
        # shortcut: 上游工具自己有 host 參數時會被蓋掉；windows-mcp 沒有，接別的服務時再改名
        schema["properties"] = {**schema.get("properties", {}), "host": HOST_PROP}
        return tool.model_copy(update={"input_schema": schema})

    async def on_call_tool(ctx, params):
        args = dict(params.arguments or {})
        host = args.pop("host", None) or None
        try:
            if params.name == LIST_HOSTS:
                text = await anyio.to_thread.run_sync(proxy.guarded, proxy.hosts_text)
                return types.CallToolResult(content=[types.TextContent(type="text", text=text)])
            target = await anyio.to_thread.run_sync(proxy.pick, host)
        except ToolError as e:
            return error(str(e))
        try:
            return await upstream(target, lambda c: c.call_tool(params.name, args))
        except Exception as e:
            proxy.forget()  # 下一次重查那台
            return error(f"{target['host']}（{target['mode']}）呼叫 {params.name} 失敗：{leaf(e)}。"
                         "用 list_hosts 看那台還在不在、驗證有沒有過（key 不對也會這樣）")

    async def upstream(target, fn):
        from mcp import Client, StdioServerParameters
        from mcp.client.streamable_http import streamable_http_client
        from mcp.shared._httpx_utils import create_mcp_http_client
        if target["mode"] == "local":
            client = await local_client(Client, StdioServerParameters)
            try:
                return await fn(client)
            except Exception:
                # stdio 掛了：收掉，下次重起（先清掉，keep_local 還沒收完前的呼叫也不會拿到它）
                proxy.local_client = None
                proxy.local_scope.cancel()
                raise
        key = os.environ.get(target["key_env"] or "", "")
        if target["key_env"] and not key:
            raise ToolError(f"環境變數 {target['key_env']} 沒有 key：agent 這台跑 remote-access key init 後重開 session")
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        async with create_mcp_http_client(headers=headers) as http, \
                Client(streamable_http_client(target["url"], http_client=http), mode="legacy", cache=None) as c:
            return await fn(c)

    local_lock = anyio.Lock()

    async def local_client(Client, StdioServerParameters):
        """本機 stdio 起一次留著（windows-mcp.exe 啟動要幾秒）；掛了下次重起。"""
        async with local_lock:
            if proxy.local_client is None:
                await tg.start(keep_local, Client, StdioServerParameters)
            return proxy.local_client

    async def keep_local(Client, StdioServerParameters, task_status):
        # 進出 Client 要在同一個 task，所以由這個 task 拿著；出錯只收這條，不帶倒整個 server
        c = None
        try:
            with anyio.CancelScope() as scope:
                async with Client(StdioServerParameters(command=proxy.local_cmd, env=dict(os.environ)),
                                  mode="legacy", cache=None) as c:
                    proxy.local_client, proxy.local_scope = c, scope
                    task_status.started()
                    await anyio.sleep_forever()
        except Exception as e:
            print(f"remote-access mcp：本機 stdio 結束：{leaf(e)}", file=sys.stderr)
        finally:
            if proxy.local_client is c:  # 已經換成新起的就不動
                proxy.local_client = None

    server = Server(f"remote-access-{proxy.service}", on_list_tools=on_list_tools, on_call_tool=on_call_tool)
    async with anyio.create_task_group() as tg:
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())
        tg.cancel_scope.cancel()

"""一個 MCP 入口（stdio）接所有 up 過的機器：工具帶 host 參數，呼叫時才查那台在哪、轉發過去。

  remote-access mcp <服務>

mcp.yaml 寫 `{command: remote-access, args: [mcp, <服務>]}`，client 用時才帶起來。<服務> 要在 services.yaml 有 proxy。
新增一台只要 `remote-access up <服務> <host>`，不改 mcp.yaml、不重開 session。

- 工具：上游工具增加互斥的 host（SSH alias）／local:true（執行入口所在裝置），另外加 list_hosts。
  local 不傳上游；alias local 仍是 SSH host。舊入口省略 host 的相容行為保留。
  有一台能用就拿它的 tools/list，存到 ~/.local/state/remote-access/mcp-tools-<服務>.json；都不能用時用這份，
  連這份都沒有就只有 list_hosts，第一次 up 後在 session 裡 /mcp 重連一次。
- 找機器：每次呼叫照 ps 的查法即時查（結果留 REMOTE_ACCESS_MCP_TTL 秒），只查 up 過的。
  host 沒填時剛好一台能用就用它，不然回錯誤列出能用的。連不上、沒在跑只讓那次呼叫失敗。
- agent 這台就是 host 那台 Windows 的 WSL（ssh config 的 HostName 第一段跟 hostname 一樣，又有 powershell.exe）時，
  不用 up，直接跑 proxy.local_stdio（windows-mcp-stdio），這支 stdio 留著給後面的呼叫用。
  這個 hostname shortcut 僅保留給 legacy；顯式 local:true 不比較 SSH alias／hostname。
- 原生 Windows 只有配置 proxy.local_stdio_windows:{command,args} 才准按需 stdio；缺配置／exe 就報錯，
  不自裝、不用 WSL Bash、不改選別台。配置是此 stdio 的啟動許可，不代表有可用桌面 session。
- 轉發到 serve、forward 的網址 + verify.path，key 每次呼叫時從 ~/.config/windows-mcp/auth.env 讀
  up 時用的變數（沒記就用 services.yaml 的 key.env），不讀環境變數：key init、rotate 完不用重開 session。
  每次呼叫重連一次上游，回的內容（含截圖的 image）原樣轉回。

依賴（mcp、PyYAML）沒裝時經 `uv run --with` 帶起來，版本釘在 REQUIREMENTS。

環境變數：
  REMOTE_ACCESS_MCP_TTL  找機器的結果留幾秒，預設 10（測試設 0）
"""
import argparse
import concurrent.futures
import contextlib
import json
import os
import shutil
import socket
import sys
import threading
import time
from pathlib import Path

import remote_access_service as ras
from remote_access_auth_env import auth_env_path, load_key
from remote_access_config import ConfigError, native_stdio_config

REQUIREMENTS_FILE = Path(__file__).resolve().with_name("requirements-mcp.txt")
REQUIREMENTS = REQUIREMENTS_FILE.read_text(encoding="utf-8").splitlines()
SKILLS_DIR = Path(__file__).resolve().parents[2]
LIST_HOSTS = "list_hosts"
# mcp 預設一個 SSE event 最多 1 MiB，windows-mcp 的 Screenshot 會超過（henry-laptop 實測）；留上限防上游亂回。
# 本機 stdio 那條逐行讀，沒有這種上限
MAX_SSE_EVENT = 64 * 1024 * 1024
UNSET = object()
HOST_PROP = {"type": "string", "description": "SSH config 的 Host alias（包含名為 local 的 alias）；與 local:true 互斥。舊 remote-access 只有一台可用時可省略"}
LOCAL_PROP = {"type": "boolean", "const": True, "description": "操作執行入口所在裝置，與 host 互斥；不是 Windows session，不傳給上游。先確認此服務的本機連線已配置"}


class ToolError(Exception):
    pass


def raise_tool_error(msg):
    raise ToolError(msg)


def leaf_exc(e):
    """anyio 的 task group 把錯誤包成好幾層 ExceptionGroup：只留最裡面那個。"""
    while isinstance(e, BaseExceptionGroup) and e.exceptions:
        e = e.exceptions[0]
    return e


def leaf(e):
    e = leaf_exc(e)
    return str(e) or repr(e)


def main(argv, prog, *, strict=False, entry=None):
    parser = argparse.ArgumentParser(prog=prog, description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split("\n\n", 1)[1])
    parser.add_argument("service", help="services.yaml 裡有 proxy 的服務名稱")
    args = parser.parse_args(argv)
    try:
        import importlib.metadata
        import yaml  # noqa: F401
        # 系統 Python 裝的是別版（mcp 1.x 的 API 不同）也走 uv
        ok = importlib.metadata.version("mcp") == REQUIREMENTS[0].split("==")[1] and sys.version_info >= (3, 11)
    except ImportError:
        ok = False
    if not ok:
        reexec(argv, entry=entry)
    ras.die = raise_tool_error  # mcp 行程裡 ras 的錯誤只讓那次呼叫失敗，不結束行程
    svc = ras.load_services().get(args.service)
    if not svc or "proxy" not in svc:
        ras.die(f"{args.service} 不能用 remote-access mcp：services.yaml 裡有 proxy 的才行"
                f"（{'、'.join(n for n, s in ras.load_services().items() if 'proxy' in s) or '現在沒有'}）")
    import anyio
    anyio.run(serve, Proxy(args.service, svc, strict=strict))


def reexec(argv, *, entry=None):
    """mcp 沒裝：經 uv 帶著釘好的版本重跑自己。uv 由 dotfiles 勾 agent-config 時裝。"""
    uv = shutil.which("uv") or str(Path.home() / ".local" / "share" / "mise" / "shims" / "uv")
    if os.environ.get("REMOTE_ACCESS_MCP_REEXEC") or not Path(uv).exists():
        ras.die("remote-access mcp 要 Python 套件 mcp：找不到 uv（dotfiles 勾 agent-config 會裝），"
                f"或自己裝 {' '.join(REQUIREMENTS)}")
    entry = str(entry or Path(__file__).resolve().parent / "remote-access")
    os.environ["REMOTE_ACCESS_MCP_REEXEC"] = "1"
    # 用 uv 環境的 python，Windows 不依賴 Unix 的 python3 名稱。
    os.execv(uv, [uv, "run", "-q", "--no-project", "--python", ">=3.11",
                  "--with-requirements", str(REQUIREMENTS_FILE), "python", "-B", entry, "mcp", *argv])


# ==========================================================================
# 找機器：同步的，在 thread 裡跑。ras 的函式出錯時 say + sys.exit，這裡收成 ToolError
# ==========================================================================

class Proxy:
    def __init__(self, service, svc, *, strict=False):
        self.service = service
        self.strict = strict
        self.svc = svc
        self.local_cmd = str(SKILLS_DIR / svc["proxy"]["local_stdio"]) if svc["proxy"].get("local_stdio") else ""
        self.lock = threading.Lock()
        self.key_locks = {}
        self.cache = {}
        self.ttl = float(os.environ.get("REMOTE_ACCESS_MCP_TTL", "10"))
        self.tools_file = ras.state_dir() / f"mcp-tools-{service}.json"
        self.local_client = None
        self.local_scope = None

    def guarded(self, fn, *args):
        """結果留 ttl 秒。同一個查法同時只跑一次；查別台的不用等（一台卡在 ssh 逾時不拖住別台）。"""
        key = (fn.__name__, *args)
        with self.lock:
            key_lock = self.key_locks.setdefault(key, threading.Lock())
        with key_lock:
            hit = self.cache.get(key)
            if hit and time.monotonic() - hit[0] < self.ttl:
                return hit[1]
            try:
                value = fn(*args)
            except ToolError:
                raise
            except Exception as e:  # ssh config 讀不到這類：只讓這次呼叫失敗
                raise ToolError(f"查機器時出錯：{e!r}") from None
            self.cache[key] = (time.monotonic(), value)
            return value

    def forget(self):
        self.cache.clear()

    def local_hosts(self):
        """agent 這台就是那台 Windows（WSL）時，ssh config 裡指到它的 Host。"""
        if self.strict or sys.platform == "win32" or not self.local_cmd or not shutil.which("powershell.exe"):
            return []
        me = socket.gethostname().split(".")[0].lower()
        return [h for h in ras.ssh_hosts() if ras.ssh_hostname(h).split(".")[0].lower() == me]

    def local_target(self):
        """本機 transport 不依賴 SSH alias；配置是按需啟動此 stdio 的許可。"""
        if sys.platform == "win32":
            native = self.svc["proxy"].get("local_stdio_windows")
            if native is None:
                raise ToolError("本機未配置 proxy.local_stdio_windows，不會自行啟動服務")
            try:
                parameters = native_stdio_config(native, environ=os.environ)
            except ConfigError as e:
                raise ToolError(str(e)) from None
            if not Path(parameters["command"]).is_file():
                raise ToolError("本機 stdio 的 command 檔案不存在；不會安裝或切換到別台")
        elif (sys.platform == "linux" and os.environ.get("WSL_INTEROP")
              and self.local_cmd and shutil.which("powershell.exe") and shutil.which("wslpath")):
            parameters = {"command": self.local_cmd, "args": []}
        else:
            raise ToolError("此環境沒有已配置的本機服務連線；不會改選 SSH host")
        return {"host": "本機（local:true）", "mode": "local", "stdio": parameters}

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
            if self.strict:
                ups = [h for s, h in ras.recorded() if s == self.service and h == host]
            else:
                same = ras.ssh_hostname(host)
                ups = [h for s, h in ras.recorded() if s == self.service and (h == host or ras.ssh_hostname(h) == same)]
            if not ups:
                return {}, {host: f"{host} 還沒 up：先跑 remote-access up {self.service} {host}"}
            rows = ras.running(self.service, ups[0])
            if not rows:
                return {}, {host: f"{host} 沒在跑：重跑 remote-access up {self.service} {host}"}
        else:
            return self.discover_all(local)
        avail = {}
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

    def discover_all(self, local):
        """local 加上 up 過的每一台；各台平行查，一台設定錯、連不上只放進不能用的。"""
        avail = {local[0]: {"host": local[0], "mode": "local"}} if local else {}
        down, seen = {}, {ras.ssh_hostname(h) for h in local}
        configured_native = sys.platform == "win32" and "local_stdio_windows" in self.svc["proxy"]
        configured_wsl = self.strict and sys.platform == "linux" and os.environ.get("WSL_INTEROP") and self.local_cmd
        if configured_native or configured_wsl:
            try:
                target = self.local_target()
                avail[target["host"]] = target
            except ToolError as e:
                down["本機（local:true）"] = str(e)
        hosts = []
        for s, h in ras.recorded():
            same = h if self.strict else ras.ssh_hostname(h) or h  # 新入口不依 hostname 猜同裝置
            if s == self.service and same not in seen:
                seen.add(same)
                hosts.append(h)

        def one(h):
            try:
                return self.guarded(self.discover, h)
            except ToolError as e:
                return {}, {h: str(e)}
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            for a, d in pool.map(one, hosts):
                avail.update(a)
                down.update(d)
        return avail, down

    def pick(self, host, local=UNSET):
        if self.strict and host is None and local is UNSET:
            raise ToolError("請指定 host（SSH alias）或 local:true；不會自動選擇裝置")
        if local is not UNSET:
            if local is not True or host is not None:
                raise ToolError("請只選 host 或 local:true，兩者互斥")
            return self.local_target()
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
        rows = [(h, "local（legacy WSL）", "stdio（舊入口 hostname shortcut）", "-") for h in local[:1]]
        if sys.platform == "win32" and "local_stdio_windows" in self.svc["proxy"]:
            rows.append(("本機（local:true）", "local", "native stdio（按需）", "已配置，未驗 readiness"))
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
    from mcp.shared.exceptions import MCPError
    from mcp_types import CONNECTION_CLOSED

    def error(msg):
        return types.CallToolResult(content=[types.TextContent(type="text", text=msg)], is_error=True)

    list_hosts = types.Tool(name=LIST_HOSTS, description="列此服務的本機 stdio 與既有 SSH host 連線：mode、網址或本機 port、驗證狀態。"
                            "已配置不等於 ready／可用桌面；host 是 SSH alias，local:true 是執行入口裝置，兩者互斥。"
                            "新 SSH 服務須明確 up，不因 alias 存在自行啟動", input_schema={"type": "object", "properties": {}})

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
            # 四個 client 各起一支：先寫暫存檔再 rename，別支不會讀到半份；寫不進去也照樣回工具
            with contextlib.suppress(OSError):
                tmp = proxy.tools_file.with_name(f"{proxy.tools_file.name}.{os.getpid()}")
                tmp.write_text(json.dumps([t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in tools]))
                os.replace(tmp, proxy.tools_file)
            break
        else:
            with contextlib.suppress(OSError, ValueError):
                tools = [types.Tool.model_validate(t) for t in json.loads(proxy.tools_file.read_text())]
        return types.ListToolsResult(tools=[list_hosts, *map(with_host, tools)])

    def with_host(tool):
        schema = dict(tool.input_schema)
        properties = schema.get("properties", {})
        if {"host", "local"} & properties.keys():
            raise ToolError("上游工具有 host/local 路由欄位衝突；停止，不覆蓋上游 schema")
        host_prop = {**HOST_PROP, "description": "SSH config 的 Host alias；與 local:true 互斥。缺目標先詢問使用者"} if proxy.strict else HOST_PROP
        schema["properties"] = {**properties, "host": host_prop, "local": LOCAL_PROP}
        selection = {"oneOf": [{"required": ["host"]}, {"required": ["local"]}]} if proxy.strict else {"not": {"required": ["host", "local"]}}
        schema["allOf"] = [*schema.get("allOf", []), selection]
        return tool.model_copy(update={"input_schema": schema})

    async def on_call_tool(ctx, params):
        args = dict(params.arguments or {})
        if "host" in args and "local" in args:
            return error("請只選 host 或 local:true，兩者互斥")
        host = args.pop("host", None) or None
        local = args.pop("local", UNSET)
        try:
            if params.name == LIST_HOSTS:
                text = await anyio.to_thread.run_sync(proxy.guarded, proxy.hosts_text)
                return types.CallToolResult(content=[types.TextContent(type="text", text=text)])
            target = await anyio.to_thread.run_sync(proxy.pick, host, local)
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
            client, scope = await local_client(Client, StdioServerParameters, target)
            try:
                return await fn(client)
            except Exception as e:
                # 只有 stdio 斷了才收掉重起；上游回錯誤不重起（windows-mcp.exe 起一次要幾秒）
                if not (isinstance(leaf_exc(e), MCPError) and leaf_exc(e).error.code != CONNECTION_CLOSED):
                    if proxy.local_client is client:  # 別的呼叫已經換成新起的就不動
                        proxy.local_client = None
                    scope.cancel()
                raise
        key_env = target["key_env"]
        key = key_env and load_key(key_env)
        if key_env and not key:
            raise ToolError(f"{auth_env_path()} 沒有 {key_env}：agent 這台跑 remote-access key init 後再呼叫一次")
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        async with create_mcp_http_client(headers=headers) as http, \
                Client(streamable_http_client(target["url"], http_client=http, max_sse_event_size=MAX_SSE_EVENT),
                       mode="legacy", cache=None) as c:
            return await fn(c)

    local_lock = anyio.Lock()

    async def local_client(Client, StdioServerParameters, target):
        """本機 stdio 起一次留著（windows-mcp.exe 啟動要幾秒）；掛了下次重起。"""
        async with local_lock:
            if proxy.local_client is None:
                await tg.start(keep_local, Client, StdioServerParameters, target)
            return proxy.local_client, proxy.local_scope

    async def keep_local(Client, StdioServerParameters, target, task_status):
        # 進出 Client 要在同一個 task，所以由這個 task 拿著；出錯只收這條，不帶倒整個 server
        c = None
        try:
            with anyio.CancelScope() as scope:
                parameters = target.get("stdio") or {"command": proxy.local_cmd}
                async with Client(StdioServerParameters(**parameters, env=dict(os.environ)),
                                  mode="legacy", cache=None) as c:
                    proxy.local_client, proxy.local_scope = c, scope
                    task_status.started()
                    await anyio.sleep_forever()
        except Exception as e:
            print(f"remote-access mcp：本機 stdio 結束：{leaf(e)}", file=sys.stderr)
        finally:
            if proxy.local_client is c:  # 已經換成新起的就不動
                proxy.local_client = None

    prefix = "device-access" if proxy.strict else "remote-access"
    server = Server(f"{prefix}-{proxy.service}", on_list_tools=on_list_tools, on_call_tool=on_call_tool)
    async with anyio.create_task_group() as tg:
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())
        tg.cancel_scope.cancel()

"""讀取單一私人服務配置並在任何遠端操作前驗證；不讀 key 或連線。"""
import argparse
import ntpath
import os
import re
import sys
from pathlib import Path

FIELDS = {"mode", "port", "local_port", "needs_desktop", "start", "stop", "verify",
          "key", "allow", "mcp", "proxy", "mcp_local_port", "hosts", "local_windows"}
NAME = re.compile(r"[A-Za-z0-9._-]+")
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class ConfigError(ValueError):
    pass


def services_path():
    explicit = os.environ.get("REMOTE_ACCESS_SERVICES")
    if explicit:
        return Path(explicit).expanduser()
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "remote-access" / "services.yaml"


def mapping(value, fields, where):
    if not isinstance(value, dict) or any(not isinstance(k, str) for k in value):
        raise ConfigError(f"{where} 必須是 mapping")
    if set(value) - fields:
        raise ConfigError(f"{where} 有不支援的欄位；請對照 services.example.yaml")


def port(value, where):
    if isinstance(value, bool) or not isinstance(value, (int, str)) or not str(value).isdigit() or not 0 < int(value) < 65536:
        raise ConfigError(f"{where} 必須是 1–65535 的 port")


def strings(value, where):
    if not isinstance(value, list) or any(not isinstance(s, str) or not s.strip() or "\n" in s or "\r" in s for s in value):
        raise ConfigError(f"{where} 必須是非空字串的清單")


NATIVE_ENV = {"LOCALAPPDATA", "APPDATA", "USERPROFILE", "PROGRAMFILES", "PROGRAMFILES(X86)", "SYSTEMROOT"}


def native_stdio_config(value, where="proxy.local_stdio_windows", environ=None):
    """靜態驗格式；提供 environ 時才展開允許的 Windows 路徑變數，不執行命令。"""
    mapping(value, {"command", "args"}, where)
    if set(value) != {"command", "args"}:
        raise ConfigError(f"{where} 必須明確提供 command 與 args")
    command, args = value["command"], value["args"]
    if not isinstance(command, str) or any(c in command for c in '\x00\r\n$"<>|*?'):
        raise ConfigError(f"{where}.command 必須是 Windows 絕對 exe 路徑")
    env = {k.upper(): v for k, v in (environ or {}).items()}

    def expand(match):
        name = match.group(1).upper()
        if name not in NATIVE_ENV:
            raise ConfigError(f"{where}.command 有不允許的環境變數")
        if environ is None:
            return r"C:\native-root"
        if not env.get(name):
            raise ConfigError(f"{where}.command 所需的環境變數未設定：{name}")
        return env[name]

    expanded = re.sub(r"%([^%]+)%", expand, command)
    drive, tail = ntpath.splitdrive(expanded)
    if ("%" in expanded or not drive or not ntpath.isabs(expanded)
            or ":" in tail or not expanded.lower().endswith(".exe")
            or any(c in expanded for c in '\x00\r\n$"<>|*?')):
        raise ConfigError(f"{where}.command 必須是 Windows 絕對 exe 路徑")
    if not isinstance(args, list) or any(not isinstance(a, str) or "\x00" in a for a in args):
        raise ConfigError(f"{where}.args 必須是無 NUL 的字串陣列")
    return {"command": expanded, "args": list(args)}


def validate_service(svc, where):
    mapping(svc, FIELDS - {"hosts"}, where)
    mode = svc.get("mode")
    if mode in ("serve", "forward"):
        replacement = "tailscale-serve" if mode == "serve" else "ssh-forward"
        raise ConfigError(f"{where}.mode 舊名稱已停用，請明確改為 {replacement}；不會自動改寫配置")
    if mode not in ("tailscale-serve", "ssh-forward", "herdr"):
        raise ConfigError(f"{where}.mode 只支援 tailscale-serve、ssh-forward、herdr")
    if "local_windows" in svc and not isinstance(svc["local_windows"], bool):
        raise ConfigError(f"{where}.local_windows 必須是 boolean")
    if "needs_desktop" in svc and not isinstance(svc["needs_desktop"], bool):
        raise ConfigError(f"{where}.needs_desktop 必須是 boolean")
    if "allow" in svc:
        strings(svc["allow"], f"{where}.allow")
    for field in ("mcp",):
        if field in svc and (not isinstance(svc[field], str) or not NAME.fullmatch(svc[field])):
            raise ConfigError(f"{where}.{field} 格式不正確")
    if "key" in svc:
        mapping(svc["key"], {"env"}, f"{where}.key")
        env = svc["key"].get("env")
        if not isinstance(env, str) or not ENV_NAME.fullmatch(env):
            raise ConfigError(f"{where}.key.env 必須是變數名稱，不是秘密值")
    if "proxy" in svc:
        proxy = svc["proxy"]
        mapping(proxy, {"local_stdio", "local_stdio_windows"}, f"{where}.proxy")
        if not proxy:
            raise ConfigError(f"{where}.proxy 必須至少配置一種 stdio")
        if "local_stdio" in proxy and (not isinstance(proxy["local_stdio"], str) or not proxy["local_stdio"].strip()):
            raise ConfigError(f"{where}.proxy.local_stdio 必須是路徑")
        if "local_stdio_windows" in proxy:
            native_stdio_config(proxy["local_stdio_windows"], f"{where}.proxy.local_stdio_windows")
    if "mcp_local_port" in svc:
        port(svc["mcp_local_port"], f"{where}.mcp_local_port")
    if mode == "herdr":
        return
    port(svc.get("port"), f"{where}.port")
    if "local_port" in svc and svc["local_port"] != "auto":
        port(svc["local_port"], f"{where}.local_port")
    if mode == "ssh-forward" and "local_port" not in svc:
        raise ConfigError(f"{where}.local_port 是 ssh-forward 的必要欄位")
    if mode == "tailscale-serve" and not svc.get("allow"):
        raise ConfigError(f"{where}.allow 是 tailscale-serve 的必要非空清單")
    start = svc.get("start")
    if not isinstance(start, list) or len(start) != 1:
        raise ConfigError(f"{where}.start 目前必須只有一個 Windows task")
    mapping(start[0], {"task"}, f"{where}.start[0]")
    task = start[0].get("task")
    mapping(task, {"name", "keep"}, f"{where}.start[0].task")
    if not isinstance(task.get("name"), str) or not NAME.fullmatch(task["name"]):
        raise ConfigError(f"{where}.start[0].task.name 格式不正確")
    if "keep" in task and not isinstance(task["keep"], bool):
        raise ConfigError(f"{where}.start[0].task.keep 必須是 boolean")
    if "stop" in svc:
        stop = svc["stop"]
        mapping(stop, {"match", "keep_running"}, f"{where}.stop")
        if "match" in stop and (not isinstance(stop["match"], str) or not NAME.fullmatch(stop["match"])):
            raise ConfigError(f"{where}.stop.match 格式不正確")
        if "keep_running" in stop and not isinstance(stop["keep_running"], bool):
            raise ConfigError(f"{where}.stop.keep_running 必須是 boolean")
    verify = svc.get("verify")
    mapping(verify, {"path", "body", "headers", "expect_without", "expect_with", "same_as_host"}, f"{where}.verify")
    if "path" in verify and (not isinstance(verify["path"], str) or not re.fullmatch(r"/[A-Za-z0-9/._-]*", verify["path"])):
        raise ConfigError(f"{where}.verify.path 格式不正確")
    for field in ("expect_without", "expect_with"):
        if field == "expect_with" and "key" not in svc and field not in verify:
            continue
        value = verify.get(field)
        if isinstance(value, bool) or not isinstance(value, (int, str)) or not str(value).isdigit() or not 100 <= int(value) <= 599:
            raise ConfigError(f"{where}.verify.{field} 必須是 HTTP 狀態碼")
    if "body" in verify and not isinstance(verify["body"], str):
        raise ConfigError(f"{where}.verify.body 必須是字串")
    if "headers" in verify:
        strings(verify["headers"], f"{where}.verify.headers")
    if "same_as_host" in verify and (not isinstance(verify["same_as_host"], str) or not re.fullmatch(r"[A-Za-z0-9_-]+", verify["same_as_host"])):
        raise ConfigError(f"{where}.verify.same_as_host 格式不正確")


def read_services(path):
    import yaml

    class UniqueLoader(yaml.SafeLoader):
        pass

    def unique_mapping(loader, node):
        pairs = loader.construct_pairs(node, deep=True)
        result = {}
        for key, value in pairs:
            if not isinstance(key, str) or key in result:
                raise ConfigError("YAML key 必須是唯一字串")
            result[key] = value
        return result

    UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, unique_mapping)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ConfigError("找不到服務配置；請由 dotfiles 部署，或參考 services.example.yaml 建立私人配置") from None
    except (OSError, UnicodeError):
        raise ConfigError("無法讀取服務配置；請檢查權限與 UTF-8 編碼") from None
    try:
        doc = yaml.load(raw, Loader=UniqueLoader)
    except ConfigError:
        raise
    except Exception:
        # scalar constructor 也可能拋 ValueError／TypeError 等，訊息含原值。
        # 只在 parser 邊界統一錯誤；不把任何私人 YAML 或原始例外印出來。
        raise ConfigError("YAML 格式錯誤；請在本機檢查配置，不會退回 example") from None
    mapping(doc, {"services"}, "配置")
    services = doc.get("services")
    if not isinstance(services, dict) or not services:
        raise ConfigError("services 必須是非空 mapping")
    for name, svc in services.items():
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise ConfigError("服務名稱格式不正確")
        mapping(svc, FIELDS, name)
        base = {k: v for k, v in svc.items() if k != "hosts"}
        if "local_windows" in base and (name != "cua" or base.get("mode") != "herdr"):
            raise ConfigError("local_windows 只允許 services.cua 的 mode: herdr base definition")
        validate_service(base, name)
        hosts = svc.get("hosts", {})
        if not isinstance(hosts, dict):
            raise ConfigError(f"{name}.hosts 必須是 mapping")
        for host, override in hosts.items():
            if not isinstance(host, str) or not NAME.fullmatch(host):
                raise ConfigError(f"{name}.hosts 的 Host 名稱格式不正確")
            mapping(override, FIELDS - {"hosts"}, f"{name}.hosts.{host}")
            if "local_windows" in override:
                raise ConfigError(f"{name}.hosts.{host}.local_windows 不允許 host override 授權本機")
            validate_service({**base, **override}, f"{name}.hosts.{host}")
    return services


def cua_local_enabled(name, definition):
    """只看已驗證的 base 許可；不解析 host override、不探測或啟服務。"""
    return name == "cua" and definition.get("mode") == "herdr" and definition.get("local_windows") is True


def load_services(path=None):
    path = Path(path) if path is not None else services_path()
    try:
        return read_services(path)
    except ImportError:
        message = "讀服務配置需要 PyYAML（python3-yaml 或 PyYAML）"
    except (ConfigError, RecursionError) as error:
        message = str(error) if isinstance(error, ConfigError) else "配置含遞迴結構，不支援"
    print(f"服務配置錯誤：{path}：{message}", file=sys.stderr)
    raise SystemExit(1)


def main(argv, prog):
    parser = argparse.ArgumentParser(prog=prog, description=__doc__)
    parser.add_argument("action", choices=["check"])
    parser.add_argument("--file", type=Path, help="只驗證指定檔案（例如 services.example.yaml）；不部署、不連線")
    args = parser.parse_args(argv)
    path = args.file or services_path()
    services = load_services(path)
    print(f"配置有效：{path}（{len(services)} 個服務）；未讀 key、未連線、未啟動服務")

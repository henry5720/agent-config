"""CUA 本機選路與單一配置許可；native owned transport 尚未完成時明確拒絕。"""
import argparse
import json
import sys

from remote_access_config import cua_local_enabled, load_services
from remote_access_target import explicit_target


def main(argv, prog):
    action = prog.split()[-1]
    parser = argparse.ArgumentParser(prog=prog, description=__doc__, allow_abbrev=False)
    parser.add_argument("service", help="本機 CUA 只接受 services.yaml 的 cua base definition")
    parser.add_argument("--local", action="store_true", required=True,
                        help="執行入口所在裝置；放在 service 後，不再提供 SSH host")
    if action == "call":
        parser.add_argument("tool", help="Cua tool 名稱")
        parser.add_argument("json", nargs="?", default="{}", help="JSON object（預設 {}）")
        parser.add_argument("--screenshot", metavar="檔案")
    elif action in ("up", "down"):
        parser.add_argument("--dry-run", action="store_true")
    if argv.index("--local") != 1:
        parser.error("--local 必須在 service 後取代 SSH host；兩種目標互斥")
    args = parser.parse_args(argv)
    explicit_target(None, args.local, local_label="--local")
    if action == "call":
        from remote_access_cua import TOOL_RE
        if not TOOL_RE.fullmatch(args.tool):
            parser.error("tool 名稱只能英數和 _")
        try:
            params = json.loads(args.json)
        except ValueError:
            parser.error("參數不是 JSON object")
        if not isinstance(params, dict):
            parser.error("參數要是 JSON object")
    services = load_services()
    if args.service not in services:
        sys.exit(f"不認得的服務：{args.service}；本機 CUA 需明確配置 cua.local_windows: true")
    if not cua_local_enabled(args.service, services[args.service]):
        sys.exit("本機 CUA 未允許：需 services.cua.local_windows: true；不會借用其他服務或 host override 的許可")
    if sys.platform != "win32":
        sys.exit("CUA --local 只接受原生 Windows；不走 WSL interop、SSH localhost 或其他服務")
    sys.exit("CUA 本機許可有效，但 native owned transport 尚未完成；未驗 session、未啟服務，不代表 ready")

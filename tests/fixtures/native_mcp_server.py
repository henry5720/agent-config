"""純 stdlib 的 stdio MCP fixture：只回傳 argv／參數，不操作桌面。"""
import json
import os
import sys
from pathlib import Path

if sys.argv[1:] != ["serve", "--transport", "stdio"]:
    sys.exit("fixture requires serve --transport stdio")
log = Path(os.environ["NATIVE_MCP_LOG"])
with log.open("a", encoding="utf-8") as f:
    f.write(json.dumps({"pid": os.getpid(), "argv": sys.argv[1:]}) + "\n")
try:
    for line in sys.stdin:
        request = json.loads(line)
        if "id" not in request:
            continue
        method = request["method"]
        if method == "initialize":
            result = {"protocolVersion": request["params"]["protocolVersion"], "capabilities": {"tools": {}},
                      "serverInfo": {"name": "native-fixture", "version": "1"}}
        elif method == "tools/list":
            properties = {"value": {"type": "string"}}
            if os.environ.get("NATIVE_MCP_COLLISION"):
                properties[os.environ["NATIVE_MCP_COLLISION"]] = {"type": "string"}
            result = {"tools": [{"name": "echo", "description": "fixture only", "inputSchema":
                                {"type": "object", "properties": properties, "required": ["value"]}}]}
        elif method == "tools/call":
            args = request["params"].get("arguments", {})
            with log.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"call": args}, ensure_ascii=False) + "\n")
            result = {"content": [{"type": "text", "text": json.dumps(args, ensure_ascii=False)}], "isError": False}
        elif method == "ping":
            result = {}
        else:
            print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "error": {"code": -32601, "message": "unknown method"}}), flush=True)
            continue
        print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}), flush=True)
finally:
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"exit": os.getpid()}) + "\n")

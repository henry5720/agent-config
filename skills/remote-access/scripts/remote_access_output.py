"""CLI／stdio 的輸出固定 UTF-8，不受父程序的 Windows code page 影響。"""
import sys


def utf8_output():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


# 舊子指令 → 新指令（移除前的過渡：印 Deprecated，行為與 exit code 不變）
REPLACEMENT = {
    "config": "windows-mcp-hosts config check",
    "up": "windows-mcp-hosts up（Windows-MCP）；轉別台的 port 用 ssh -N -L 127.0.0.1:<本機 port>:127.0.0.1:<port> <host>",
    "down": "windows-mcp-hosts down（Windows-MCP）；ssh -N -L 前景跑，結束它就收",
    "ps": "windows-mcp-hosts ps",
    "key": "windows-mcp-hosts key",
    "funnel": "tailscale funnel <port>（Ctrl+C 收）",
    "quick-tunnel": "cloudflared tunnel --url http://localhost:<port>（Ctrl+C 收）",
}


def deprecated(prog, command):
    sys.stderr.write(f"Deprecated: {prog} {command} 即將移除，改用 {REPLACEMENT[command]}\n")

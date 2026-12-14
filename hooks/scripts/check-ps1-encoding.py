#!/usr/bin/env python3
"""PowerShell 檔有非 ASCII 字元（中文）卻沒有 BOM 就報錯：Windows PowerShell 5.1 會用系統編碼（繁中是 Big5）讀它。

  check-ps1-encoding.py <檔案>...   檢查這些檔，有問題 exit 1（CI 用）
  check-ps1-encoding.py --hook      從 stdin 讀 PostToolUse 的 JSON（Claude Code、Codex 共用），有問題 exit 2

hook 從 tool_input 找提到的 .ps1、.psm1、.psd1，所以編輯工具、bash 的 heredoc、Codex 的 apply_patch 都查得到；
只看剛改過的檔，單純讀或執行舊檔不會報。
"""
import json
import re
import sys
import time
from pathlib import Path

BOMS = (b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")
NAME = re.compile(r"""[^\s"'`<>|;&()=]+\.ps(?:1|m1|d1)(?![\w.])""", re.I)
RECENT = 30  # 秒


def bad(path):
    data = path.read_bytes()
    # 寫明要 PowerShell 7 的檔不會給 5.1 跑
    return not (data.isascii() or data.startswith(BOMS) or re.search(rb"(?im)^#requires\s+-version\s+7", data))


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (dict, list)):
        for v in value.values() if isinstance(value, dict) else value:
            yield from strings(v)


def mentioned(event):
    # shortcut: 指令裡先 cd 再用相對路徑、檔名有空白、變數組出來的路徑找不到；漏掉的靠 CI
    cwd = Path(event.get("cwd") or ".")
    tool_input = event.get("tool_input")
    names = {n for s in strings(tool_input) for n in NAME.findall(s)}
    if isinstance(tool_input, dict) and isinstance(tool_input.get("file_path"), str):
        names.add(tool_input["file_path"])
    for p in sorted({cwd / Path(n).expanduser() for n in names}):
        if p.suffix.lower() in (".ps1", ".psm1", ".psd1") and p.is_file() and time.time() - p.stat().st_mtime < RECENT:
            yield p


def main(argv):
    hook = argv == ["--hook"]
    if not argv or (argv[0].startswith("-") and not hook):
        sys.exit(__doc__)
    found = [p for p in (mentioned(json.load(sys.stdin)) if hook else map(Path, argv)) if bad(p)]
    for p in found:
        print(f"{p}：有中文但沒有 BOM，Windows PowerShell 5.1 會讀成亂碼或解析失敗。"
              f"補 BOM：sed -i '1s/^/\\xef\\xbb\\xbf/' '{p}'；這個 repo 規定只用 ASCII 就改掉中文。", file=sys.stderr)
    return (2 if hook else 1) if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""agent 這台的 ~/.config/windows-mcp/auth.env：固定 key 唯一存放的地方，讀寫都在這裡。

一行一個 `export <變數>='<key>'`（資料夾 700、檔案 600）。up、ps、mcp 每次從這裡讀，不讀環境變數：
環境變數是 shell 啟動時抄的一份，rotate 後是舊的。
"""
import os
import re
from pathlib import Path


def auth_env_path():
    return Path.home() / ".config" / "windows-mcp" / "auth.env"


def read_lines(path):
    return path.read_text().splitlines() if path.exists() else []


def saved_key(lines, name):
    for line in lines:
        # 引號可有可無：key init 寫單引號，手寫的常沒加或用雙引號（#154）
        m = re.fullmatch(rf"""\s*(?:export\s+)?{name}=(['"]?)([^'"\s]*)\1\s*""", line)
        if m:
            return m.group(2)
    return ""


def load_key(key_env):
    """每次都從檔案讀。"""
    return saved_key(read_lines(auth_env_path()), key_env)


def var_re(name):
    return re.compile(rf"^\s*(export\s+)?{name}=")


def save_key(path, lines, name, key):
    """把 name 那行換成新 key（沒有就加在最後），其他行照留。先寫暫存檔再 rename，不會寫到一半。"""
    line = f"export {name}='{key}'"
    out = [line if var_re(name).match(l) else l for l in lines]
    if line not in out:
        out.append(line)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(out) + "\n")
    os.replace(tmp, path)

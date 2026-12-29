"""離線列出 SSH alias／Include 候選；不求值 Match，不執行 ssh -G。"""
import glob
import itertools
import re
import shlex
from pathlib import Path


def inventory(path=None):
    path = Path(path) if path is not None else Path.home() / ".ssh" / "config"
    aliases, warnings, seen = [], [], set()

    def warn(message):
        if message not in warnings:
            warnings.append(message)

    def visit(source, depth=0, conditional=False):
        try:
            canonical = source.resolve()
        except (OSError, RuntimeError):
            warn("Include 路徑無法解析；名錄可能不完整")
            return conditional
        if canonical in seen:
            warn("Include 重複或循環；只列舉一次，不求值條件")
            return conditional
        if depth > 16 or len(seen) >= 128:
            warn("Include 超過安全列舉上限；名錄可能不完整")
            return conditional
        seen.add(canonical)
        try:
            if source.stat().st_size > 1024 * 1024:
                warn("SSH 配置過大；名錄可能不完整")
                return conditional
            text = source.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            if depth:
                warn("有 Include 檔案不存在；名錄可能不完整")
            return conditional
        except (OSError, UnicodeError):
            warn("有 SSH 配置無法讀取；名錄可能不完整")
            return conditional
        for line in text.splitlines():
            try:
                line = re.sub(r"^(\s*[A-Za-z][A-Za-z0-9]*)\s*=\s*", r"\1 ", line, count=1)
                tokens = shlex.split(line, comments=True, posix=True)
            except ValueError:
                warn("有 SSH 配置無法靜態解析；實際連線交給 OpenSSH")
                continue
            if not tokens:
                continue
            key = tokens[0].lower()
            if key == "match":
                conditional = True
                warn("Match 條件未求值；Include／Host 僅為候選，存在不等於可連或獲准啟服務")
            elif key == "host":
                conditional = True
                for name in tokens[1:]:
                    if (name and not name.startswith("-") and not any(c in name for c in "*?![]")
                            and not any(c.isspace() for c in name) and name not in aliases):
                        aliases.append(name)
            elif key == "include":
                if conditional:
                    warn("Host／Match 內的 Include 未求值；列出的是候選 alias，不是已驗證裝置")
                for pattern in tokens[1:]:
                    if not pattern or "$" in pattern or "%" in pattern or "\x00" in pattern:
                        warn("Include 含未支援的展開；實際連線交給 OpenSSH")
                        continue
                    try:
                        candidate = Path(pattern).expanduser()
                    except RuntimeError:
                        warn("Include 的 home 無法展開；名錄可能不完整")
                        continue
                    if not candidate.is_absolute():
                        # OpenSSH user config 的相對 Include 一律以 ~/.ssh 為準，不是目前子檔目錄。
                        candidate = Path.home() / ".ssh" / candidate
                    matches = list(itertools.islice(glob.iglob(str(candidate)), 1025))
                    if len(matches) > 1024:
                        warn("Include glob 超過安全列舉上限；名錄可能不完整")
                        matches = matches[:1024]
                    matches.sort()
                    if not matches:
                        warn("Include 沒有符合檔案；名錄可能不完整")
                    for match in matches:
                        conditional = visit(Path(match), depth + 1, conditional)
        return conditional

    visit(path)
    return {"aliases": aliases, "warnings": warnings}

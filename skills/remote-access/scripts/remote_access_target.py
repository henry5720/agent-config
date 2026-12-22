"""共用顯式選機判斷；不讀配置、不解析 alias，也不建立連線。"""


def reject_local_abbreviations(argv):
    """選機旗標須完整拼寫；保留其他 legacy option 的既有解析行為。"""
    flags = ("--local", "--local-port")
    for token in argv:
        option = token.split("=", 1)[0]
        if len(option) > 2 and option.startswith("--") and option not in flags:
            if any(flag.startswith(option) for flag in flags):
                raise ValueError("請完整使用 --local 或 --local-port；選機相關旗標不接受縮寫")

"""共用顯式選機判斷；不讀配置、不解析 alias，也不建立連線。"""

UNSET = object()


def reject_local_abbreviations(argv):
    """選機旗標須完整拼寫；保留其他 legacy option 的既有解析行為。"""
    flags = ("--local", "--local-port")
    for token in argv:
        option = token.split("=", 1)[0]
        if len(option) > 2 and option.startswith("--") and option not in flags:
            if any(flag.startswith(option) for flag in flags):
                raise ValueError("請完整使用 --local 或 --local-port；選機相關旗標不接受縮寫")


def explicit_target(host, local=UNSET, *, required=True, local_label="local:true"):
    """只驗互斥／缺目標；host 字面 local 永遠仍為 SSH alias。"""
    if local is not UNSET:
        if local is not True or host is not None:
            raise ValueError(f"請只選 host 或 {local_label}，兩者互斥")
        return "local"
    if required and not host:
        raise ValueError(f"請指定 host（SSH alias）或 {local_label}；不會自動選擇裝置")
    return "ssh" if host is not None else None

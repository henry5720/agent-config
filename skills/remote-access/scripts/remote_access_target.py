"""共用顯式選機判斷；不讀配置、不解析 alias，也不建立連線。"""

UNSET = object()


def explicit_target(host, local=UNSET, *, required=True, local_label="local:true"):
    """只驗互斥／缺目標；host 字面 local 永遠仍為 SSH alias。"""
    if local is not UNSET:
        if local is not True or host is not None:
            raise ValueError(f"請只選 host 或 {local_label}，兩者互斥")
        return "local"
    if required and not host:
        raise ValueError(f"請指定 host（SSH alias）或 {local_label}；不會自動選擇裝置")
    return "ssh" if host is not None else None

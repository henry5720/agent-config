"""只啟官方 CLI argv；normal輸出串流原始 bytes，health才有界記憶體擷取。"""
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass

from remote_access_cua_windows import Refused, finite_job


@dataclass
class Result:
    code: int
    out: bytes = b""
    err: bytes = b""
    status: str = "exited"


def run_cli(argv, *, payload=None, timeout=60, capture=False, limit=65536):
    env = {**os.environ, "DO_NOT_TRACK": "1", "CUA_DRIVER_RS_TELEMETRY_ENABLED": "0"}
    process = subprocess.Popen(argv, stdin=subprocess.PIPE if payload is not None else subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False, env=env,
                               creationflags=(0x4 | 0x08000000) if os.name == "nt" else 0)
    job = closer = None
    try:
        if os.name == "nt":
            job, closer = finite_job(process)
    except BaseException:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=3)
        process.stdout.close(); process.stderr.close()
        if process.stdin:
            process.stdin.close()
        raise
    buffers = [bytearray(), bytearray()]
    counts = [0, 0]
    overflow = threading.Event(); broken = threading.Event()
    def read(index, stream):
        try:
            while data := os.read(stream.fileno(), 4096):
                counts[index] += len(data)
                if capture:
                    if sum(counts) > limit:
                        overflow.set()
                    elif not overflow.is_set():
                        buffers[index].extend(data)
                else:
                    target = sys.stdout.buffer if index == 0 else sys.stderr.buffer
                    target.write(data); target.flush()
        except (OSError, ValueError):
            broken.set()
        finally:
            stream.close()
    threads = [threading.Thread(target=read, args=(i, stream), daemon=True)
               for i, stream in enumerate((process.stdout, process.stderr))]
    for thread in threads:
        thread.start()
    def write():
        try:
            if payload is not None:
                process.stdin.write(payload)
        except (OSError, ValueError):
            pass  # 官方 CLI 可能提早拒絕輸入；仍傳回它的 bytes／exit。
        finally:
            if process.stdin:
                try:
                    process.stdin.close()
                except OSError:
                    pass
    writer = threading.Thread(target=write, daemon=True); writer.start()
    end = time.monotonic() + timeout
    status = "exited"
    try:
        while process.poll() is None or any(t.is_alive() for t in threads) or writer.is_alive():
            if overflow.is_set():
                status = "limit"; break
            if time.monotonic() >= end:
                status = "timeout"; break
            time.sleep(0.01)
    except KeyboardInterrupt:
        status = "cancelled"
    finally:
        # Job涵蓋官方 finite wrapper 的所有後代；未使用內部wrapped-child旗標。
        if job is not None:
            closer(job); job = None
        if process.poll() is None:
            process.kill()
        process.wait(timeout=3)
        for thread in [*threads, writer]:
            thread.join(timeout=3)
    if any(t.is_alive() for t in [*threads, writer]):
        raise Refused("CLI 清理或 EOF 無法確認；不重試")
    if status != "exited":
        return Result(130 if status == "cancelled" else 124, status=status)
    if broken.is_set():
        raise Refused("CLI stream 失敗；不重試")
    return Result(process.returncode, bytes(buffers[0]), bytes(buffers[1]))

"""CUA --local（Deprecated：改用 mise 任務 cua:up 與官方 cua-driver status/stop/call）：選定並管理自有官方 CLI，保持其 bytes／exit；不實作 Driver 協定。"""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile
import time

from remote_access_config import cua_local_enabled, load_services
from remote_access_target import explicit_target
from remote_access_cua_windows import NativeWindows, Refused
from remote_access_cua_process import run_cli

STARTUP_TIMEOUT = 10


def health_code(result):
    if result.status != "exited":
        return result.status if result.status in ("timeout", "limit", "cancelled") else "invalid"
    if result.code:
        return "exit"
    if result.err:
        return "stderr"
    try:
        report = json.loads(result.out.decode("utf-8"))
        if not isinstance(report, dict) or set(report) not in (
                {"schema_version", "platform", "driver_version", "overall", "checks"},
                {"schema_version", "platform", "driver_version", "overall", "checks", "build"}):
            return "invalid"
        if (report["schema_version"] != "1" or report["platform"] != "win32" or report["overall"] != "ok"
                or not isinstance(report["driver_version"], str) or not re.fullmatch(r"\d+\.\d+\.\d+", report["driver_version"])
                or not isinstance(report["checks"], list)):
            return "invalid"
        if "build" in report:
            build = report["build"]
            if (not isinstance(build, dict) or set(build) != {"version", "git_sha", "exe_sha256"}
                    or build["version"] != report["driver_version"]
                    or not isinstance(build["git_sha"], str) or not re.fullmatch(r"(?:[0-9a-f]{7,64})?", build["git_sha"])
                    or not isinstance(build["exe_sha256"], str) or not re.fullmatch(r"(?:[0-9a-f]{64})?", build["exe_sha256"])):
                return "invalid"
        required = {"binary_version", "platform_supported", "session_active"}
        skipped = {"bundle_identity", "tcc_accessibility", "tcc_screen_recording", "ax_capability", "screen_capture_capability"}
        seen = set()
        for check in report["checks"]:
            if (not isinstance(check, dict) or set(check) - {"name", "status", "message", "hint", "data"}
                    or any(not isinstance(check.get(k), str) for k in ("name", "status", "message"))
                    or check["name"] in seen):
                return "invalid"
            seen.add(check["name"])
            if check["name"] in required:
                if check["status"] != "pass":
                    return "checks"
            elif check["name"] not in skipped or check["status"] != "skip":
                return "invalid"
        return "ok" if required <= seen else "checks"
    except (ValueError, UnicodeError, TypeError):
        return "invalid"


class LocalCua:
    def __init__(self, api=None):
        self.api = api or NativeWindows()
        self.context = self.api.context()
        self.exe, self.root = self.api.locations()
        self.exe = Path(self.exe); self.root = Path(self.root)
        self.canonical = self.api.canonical_exe(self.exe)
        if self.root.parent.exists():
            self.api.secure(self.root.parent, self.context["sid"])
        if self.root.exists():
            self.api.secure(self.root, self.context["sid"])
        self.path = self.root / "state.json"

    def argv(self, *args):
        return self.api.command(self.exe, *args)

    @contextmanager
    def lock(self):
        self.root.mkdir(parents=True, exist_ok=True)
        self.api.secure(self.root.parent, self.context["sid"])
        self.api.secure(self.root, self.context["sid"])
        path = self.root / "owner.lock"
        if path.exists():
            self.api.secure(path, self.context["sid"])
        with path.open("a+b") as stream:
            self.api.secure(path, self.context["sid"])
            try:
                if os.name == "nt":
                    import msvcrt
                    if path.stat().st_size == 0:
                        stream.write(b"0"); stream.flush()
                    stream.seek(0); msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise Refused("另一個本機 CUA 操作持有 lock；不重試") from None
            try:
                yield
            finally:
                if os.name == "nt":
                    stream.seek(0); msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)

    def save(self, state):
        if self.path.exists():
            self.api.secure(self.path, self.context["sid"])
        fd, name = tempfile.mkstemp(prefix="state-", suffix=".tmp", dir=self.root)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                json.dump(state, out); out.flush(); os.fsync(out.fileno())
            self.api.secure(Path(name), self.context["sid"])
            os.replace(name, self.path)
        finally:
            Path(name).unlink(missing_ok=True)

    def load(self):
        if not self.path.exists():
            return None
        self.api.secure(self.path, self.context["sid"])
        try:
            if self.path.stat().st_size > 8192:
                raise ValueError()
            state = json.loads(self.path.read_text(encoding="utf-8"))
            if (set(state) != {"schema", "pid", "created", "exe", "session", "sid", "nonce", "socket", "pidfile"}
                    or state["schema"] != 1 or type(state["pid"]) is not int or state["pid"] <= 0
                    or type(state["created"]) is not int or state["created"] <= 0
                    or state["sid"] != self.context["sid"] or state["session"] != self.context["session"]
                    or state["exe"] != self.canonical or not re.fullmatch("[0-9a-f]{32}", state["nonce"])
                    or state["socket"] != "\\\\.\\pipe\\agent-config-cua-" + state["nonce"]
                    or state["pidfile"] != state["nonce"] + ".pid"):
                raise ValueError()
            return state
        except (ValueError, TypeError, KeyError):
            raise Refused("本機 CUA state 身分／session／格式不符；不呼叫或清除") from None

    def check(self, state, peer=True, allow_missing_pid=False):
        if self.api.context() != self.context:
            raise Refused("登入身分或 session 已改變")
        actual = self.api.inspect(state["pid"])
        if actual is None:
            return False
        if actual != {k: state[k] for k in ("pid", "created", "exe", "session", "sid")}:
            raise Refused("程序已知錯配／foreign；不呼叫或停止")
        pidfile = self.root / state["pidfile"]
        if not pidfile.is_file():
            if not allow_missing_pid or pidfile.exists() or pidfile.is_symlink():
                raise Refused("自有 PID 檔缺失或類型不符")
        else:
            self.api.secure(pidfile, self.context["sid"])
            if pidfile.stat().st_size > 32 or pidfile.read_text(encoding="utf-8-sig").strip() != str(state["pid"]):
                raise Refused("PID 檔不符；不呼叫或停止")
        if peer:
            self.api.peer_check(state["socket"], state["pid"])
        return True

    def clear(self, state):
        # 只收本紀錄的固定檔名；不掃描／終止其他 Driver。
        pidfile = self.root / state["pidfile"]
        if pidfile.exists():
            self.api.secure(pidfile, self.context["sid"])
            pidfile.unlink()
        self.path.unlink(missing_ok=True)

    def health(self, state):
        if not self.check(state):
            return "stopped"
        return health_code(run_cli(self.argv("call", "health_report", "--socket", state["socket"]),
                                  payload=b'{"include":["binary_version","platform_supported","session_active"]}',
                                  timeout=10, capture=True))

    def preview(self, action):
        # 不建root/lock、不清stale、不啟health CLI；此快照不是操作前的lock承諾。
        state = self.load()
        alive = bool(state and self.check(state, peer=False, allow_missing_pid=action == "down"))
        if state and not alive and self.api.pipe_present(state["socket"]):
            raise Refused("stale socket 仍存在；拒絕 foreign")
        print(json.dumps({"dry_run": True, "action": action,
                          "state": "running" if alive else "stale" if state else "absent"}))
        return 0

    def dispatch(self, action, args):
        if getattr(args, "dry_run", False):
            return self.preview(action)
        with self.lock():
            state = self.load()
            if state and not self.check(state, peer=False, allow_missing_pid=action == "down"):
                if self.api.pipe_present(state["socket"]):
                    raise Refused("已退出程序的 socket 仍存在；拒絕 foreign，不換 endpoint")
                self.clear(state); state = None
            if action == "up":
                if state:
                    code = self.health(state)
                    print(json.dumps({"state": "running", "health": code})); return 0 if code == "ok" else 1
                nonce = secrets.token_hex(16)
                socket = "\\\\.\\pipe\\agent-config-cua-" + nonce
                if self.api.pipe_present(socket):
                    raise Refused("新 socket 已存在，拒絕 foreign")
                pidfile = self.root / (nonce + ".pid")
                process = self.api.launch(self.argv("serve", "--socket", socket, "--pid-file", str(pidfile)))
                try:
                    identity = self.api.inspect(process.pid)
                    if not identity or identity["exe"] != self.canonical or any(identity[k] != self.context[k] for k in ("sid", "session")):
                        raise Refused("新 serve 程序身分無法確認；不以名稱掃殺")
                    state = {"schema": 1, **identity, "nonce": nonce, "socket": socket, "pidfile": pidfile.name}
                    self.save(state)
                    end = time.monotonic() + STARTUP_TIMEOUT
                    while not pidfile.exists() or not self.api.pipe_present(socket):
                        if process.poll() is not None or time.monotonic() >= end:
                            raise Refused("serve 未在期限內 ready；回復本次owned launch，不重試")
                        time.sleep(0.05)
                    code = self.health(state)
                    if code == "cancelled":
                        raise KeyboardInterrupt
                    if code != "ok":
                        raise Refused("startup health: " + code)
                    process.commit()
                except BaseException:
                    # 即使inspect/save失敗，也只收本次持有的Job/process，不以PID掃殺。
                    process.rollback()
                    if self.path.exists():
                        if state is None or self.load() != state:
                            raise Refused("rollback後state錯配；不刪foreign紀錄")
                        self.path.unlink()
                    if pidfile.exists():
                        self.api.secure(pidfile, self.context["sid"])
                        pidfile.unlink()
                    raise
                print(json.dumps({"state": "running", "health": code})); return 0
            if action == "ps":
                code = self.health(state) if state else "stopped"
                print(json.dumps({"state": "running" if state else "stopped", "health": code}))
                return 0 if code in ("ok", "stopped") else 1
            if state is None:
                if action == "down":
                    print("CUA local stopped"); return 0
                raise Refused("CUA local 尚未 up；不自起服務或使用其他 endpoint")
            if action == "down" and not (self.root / state["pidfile"]).exists() and not self.api.pipe_present(state["socket"]):
                self.api.recover(state)
                self.clear(state)
                print("CUA local starting process recovered"); return 0
            if not self.check(state, allow_missing_pid=action == "down"):
                raise Refused("自有程序已退出")
            if action == "down":
                result = run_cli(self.argv("stop", "--socket", state["socket"], "--expected-pid", str(state["pid"])))
                if result.status != "exited":
                    raise Refused("stop 逾時／取消；結果未知，不重試、不強殺 daemon")
                if result.code:
                    return result.code
                end = time.monotonic() + 3
                while self.api.inspect(state["pid"]) is not None and time.monotonic() < end:
                    time.sleep(0.05)
                if self.api.inspect(state["pid"]) is not None:
                    raise Refused("stop 後程序仍存在；保留紀錄，不強殺")
                self.clear(state); return result.code
            argv = self.argv("call", args.tool, "--socket", state["socket"])
            if args.screenshot:
                argv += ["--screenshot-out-file", args.screenshot]
            result = run_cli(argv, payload=args.json.encode("utf-8"))
            if result.status != "exited":
                print("CUA call 逾時／取消，結果未知；不重試", file=sys.stderr)
            return result.code


def main(argv, prog):
    action = prog.split()[-1]
    parser = argparse.ArgumentParser(prog=prog, description=__doc__, allow_abbrev=False)
    parser.add_argument("service")
    parser.add_argument("--local", action="store_true", required=True)
    if action == "call":
        parser.add_argument("tool")
        parser.add_argument("json", nargs="?", default="{}")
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
            if not isinstance(json.loads(args.json), dict):
                raise ValueError()
        except ValueError:
            parser.error("參數要是 JSON object")
    services = load_services()
    if args.service not in services or not cua_local_enabled(args.service, services[args.service]):
        sys.exit("本機 CUA 未允許：需 services.cua.local_windows: true；不借 host override 或其他服務許可")
    if sys.platform != "win32":
        sys.exit("CUA --local 只接受原生 Windows；不走 WSL、SSH localhost 或其他服務")
    try:
        code = LocalCua().dispatch(action, args)
        if os.name == "nt" and code >= 0x80000000:
            code -= 0x100000000  # sys.exit 接受 signed long；保留 Windows 原始 DWORD bits。
        sys.exit(code)
    except KeyboardInterrupt:
        print("CUA 操作取消；startup只回復當次持有程序，其他unknown不重試或盲殺", file=sys.stderr)
        sys.exit(130)
    except (Refused, OSError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)

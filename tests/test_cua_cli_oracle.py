"""僅 PR198 hosted Windows opt-in：固定簽章 CLI 對 fake pipe；日常 suite 不下載。"""
import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.request
import zipfile

FIXTURES = Path(__file__).resolve().parent / "fixtures"
ASSET = "https://github.com/trycua/cua/releases/download/cua-driver-rs-v0.73.7/cua-driver-rs-0.73.7-windows-x86_64-binary.zip"
ASSET_SIZE = 33202254
ASSET_SHA = "6c631eabe1504c613d16567a2df245c441a7f37f11ca7818416e5085f9b2d8c3"
OPT_IN = os.environ.get("CUA_CLI_ORACLE") == "1"
PREFIX = "cua-cli-oracle-"
SIGNATURE_STAGES = ("entry", "home-check-enter", "home-check-valid", "manifest-check-enter", "manifest-check-valid",
                    "search-check-enter", "search-check-returned", "import-enter", "import-returned",
                    "source-check-enter", "source-check-valid", "source-rejected", "verify-enter", "verify-returned",
                    "signature-valid", "signature-rejected", "signer-enter", "signer-valid", "signer-rejected", "helper-error")
SIGNATURE_FLAGS = ("pshome-matches-shell", "manifest-exists", "fixed-path-no-reparse", "manifest-readable",
                   "builtin-search-listed", "command-source-valid")
ACTOR_FLAGS = ("utility-pshome-matches-shell", "utility-manifest-exists", "utility-fixed-path-no-reparse",
               "utility-manifest-readable", "utility-all-sources-valid", "utility-New-Object-source-valid",
               "utility-ConvertFrom-Json-source-valid", "utility-ConvertTo-Json-source-valid", "utility-Start-Sleep-source-valid")
ACTOR_STAGES = ("entry", "utility-check-enter", "utility-path-valid", "utility-import-enter", "utility-import-returned",
                "utility-source-check-enter", "utility-source-check-valid", "utility-rejected", "utility-helper-error",
                "encoding-enter", "encoding-returned", "case-read-enter", "case-read", "process-opened",
                "records-ready", "process-known", "stop-check-enter", "stop-check-returned", "stop-observed",
                "pipe-enter", "pipe-created", "ready", "accepted", "request", "loop-budget-expired", "exiting")
HEALTH_STAGES = ("entry", "utility-check-enter", "utility-path-valid", "utility-import-enter", "utility-import-returned",
                 "utility-source-check-enter", "utility-source-check-valid", "utility-rejected", "utility-helper-error",
                 "validator-load-enter", "validator-load-returned", "input-decoded", "validator-enter", "validator-returned", "helper-error")
PARENT_STAGES = ("spawn-before", "spawn-after", "deadline", "kill", "exit", "streams-finished",
                 "ready-seen", "ready-deadline", "startup-failed", "stop-write-before", "stop-write-after")


def mark_parent(root, stage):
    if stage not in PARENT_STAGES:
        raise ValueError("unknown diagnostic stage")
    (root / ("parent-" + stage)).write_text(str(621355968000000000 + time.time_ns() // 100), encoding="ascii")


def safe_marker(root, name):
    try:
        with (root / name).open("rb") as source:
            value = source.read(33)
        return value.decode("ascii") if 0 < len(value) <= 32 else ""
    except (OSError, UnicodeError):
        return ""


def stage_summary(root, stages, flags=()):
    def ticks(name):
        value = safe_marker(root, name)
        return int(value) if value.isascii() and value.isdigit() and len(value) <= 20 else None
    origin = ticks("parent-spawn-before")
    child = {s: ticks("diag-" + s) for s in stages}
    parent = {s: ticks("parent-" + s) for s in PARENT_STAGES}
    relative = lambda values: {s: (v - origin) // 10000 for s, v in values.items() if v is not None and origin is not None}
    version = safe_marker(root, "ps-version")
    version = version if version and all(c in "0123456789." for c in version) else "unavailable"
    values = {s: safe_marker(root, "flag-" + s) for s in flags}
    return {"stages": {s: v is not None for s, v in child.items()}, "stage_ms": relative(child),
            "parent_ms": relative(parent), "ps_version": version,
            "flags": {s: v == "true" if v in ("true", "false") else None for s, v in values.items()}}


def runner_summary():
    result = {}
    for name in ("ImageOS", "ImageVersion"):
        value = os.environ.get(name, "")
        result[name] = value if 0 < len(value) <= 64 and all(c.isascii() and (c.isalnum() or c in "._-") for c in value) else "unavailable"
    result["os_build"] = sys.getwindowsversion().build if sys.platform == "win32" else None
    return result


class FixtureCapture:
    """立即消費兩條 pipe；只回報固定分類與計數，不輸出原文。"""
    def __init__(self, process):
        self.data = [bytearray(), bytearray()]
        self.counts = [0, 0]
        self.overflow = threading.Event()
        self.error = threading.Event()
        self.threads = []
        for index, stream in enumerate((process.stdout, process.stderr)):
            thread = threading.Thread(target=self.drain, args=(index, stream), daemon=True)
            self.threads.append(thread)
            thread.start()

    def drain(self, index, stream):
        try:
            while chunk := os.read(stream.fileno(), 4096):
                self.counts[index] += len(chunk)
                if len(self.data[index]) + len(chunk) <= 65536:
                    self.data[index].extend(chunk)
                else:
                    self.overflow.set()
        except OSError:
            self.error.set()
        finally:
            stream.close()

    def finish(self):
        for thread in self.threads:
            thread.join(timeout=3)
        return not any(t.is_alive() for t in self.threads)

    def classification(self):
        text = bytes(self.data[1]).decode("utf-8", errors="replace").lower()
        labels = ("parsererror", "parameterbinding", "convertfrom-json", "namedpipeserverstream", "new-object")
        result = {label: label in text for label in labels}
        result["clixml"] = "#< clixml" in text
        result["utf8_invalid"] = "\ufffd" in text
        return result


def require_hosted():
    if not (os.environ.get("CUA_CLI_ORACLE") == "1" and sys.platform == "win32"
            and os.environ.get("GITHUB_ACTIONS") == "true"
            and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
            and os.environ.get("RUNNER_ARCH") == "X64"
            and os.environ.get("GITHUB_REF", "").startswith("refs/pull/198/")):
        raise RuntimeError("oracle 僅允許 PR198 GitHub-hosted Windows X64")


def scoped_env(root):
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "PROCESSOR_ARCHITECTURE") if k in os.environ}
    for name in ("home", "temp", "roaming", "local"):
        (root / name).mkdir(exist_ok=True)
    env.update(HOME=str(root / "home"), USERPROFILE=str(root / "home"), APPDATA=str(root / "roaming"),
               LOCALAPPDATA=str(root / "local"), TEMP=str(root / "temp"), TMP=str(root / "temp"),
               DO_NOT_TRACK="1", CUA_DRIVER_RS_TELEMETRY_ENABLED="0")
    return env


def bounded_process(argv, *, env, cwd, timeout=20, diag_root=None, diag_kind="signature", input_kind=None):
    """單一 owned process；個別 CUA child marker 阻止 finite CLI 再包一層。"""
    if diag_kind not in ("signature", "health") or input_kind not in (None, "official-report", "unknown-fields", "invalid-utf8"):
        raise ValueError("invalid fixed diagnostic category")
    if diag_root is not None:
        mark_parent(diag_root, "spawn-before")
    process = subprocess.Popen(argv, env=env, cwd=cwd, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)
    if diag_root is not None:
        mark_parent(diag_root, "spawn-after")
    output = [bytearray(), bytearray()]
    overflow = threading.Event()
    read_error = threading.Event()

    def drain(index, stream):
        try:
            while True:
                chunk = os.read(stream.fileno(), 4096)
                if not chunk:
                    return
                if len(output[index]) + len(chunk) > 1024 * 1024:
                    overflow.set()
                else:
                    output[index].extend(chunk)
        except OSError:
            read_error.set()
        finally:
            stream.close()

    readers = [threading.Thread(target=drain, args=(i, stream), daemon=True)
               for i, stream in enumerate((process.stdout, process.stderr))]
    for reader in readers:
        reader.start()
    end = time.monotonic() + timeout
    failure = None
    try:
        while process.poll() is None:
            if overflow.is_set():
                failure = "oracle output limit"
                break
            if time.monotonic() >= end:
                failure = "oracle process timeout"
                if diag_root is not None:
                    mark_parent(diag_root, "deadline")
                break
            time.sleep(0.01)
    finally:
        waited = False
        try:
            if process.poll() is None:
                if diag_root is not None:
                    mark_parent(diag_root, "kill")
                process.kill()
            process.wait(timeout=3)
            waited = True
            if diag_root is not None:
                mark_parent(diag_root, "exit")
        finally:
            for reader in readers:
                reader.join(timeout=3)
            eof = not any(r.is_alive() for r in readers)
            if diag_root is not None:
                if eof:
                    mark_parent(diag_root, "streams-finished")
                stages, flags = (SIGNATURE_STAGES, SIGNATURE_FLAGS) if diag_kind == "signature" else (HEALTH_STAGES, ACTOR_FLAGS)
                print("CUA_ORACLE_" + diag_kind.upper() + "_DIAG " + json.dumps({
                    **stage_summary(diag_root, stages, flags), "reason": failure or "returned",
                    "exit_code": process.returncode, "wait_confirmed": waited, "eof": eof,
                    "stdout_captured_bytes": len(output[0]), "stderr_captured_bytes": len(output[1]),
                    "overflow": overflow.is_set(), "read_error": read_error.is_set(),
                    "prelookup": False, "explicit_builtin_import": True, "input_kind": input_kind,
                    "original_signature_path_acceptance": False}, sort_keys=True))
    if failure or overflow.is_set() or read_error.is_set() or any(r.is_alive() for r in readers):
        raise RuntimeError(failure or "oracle stream cleanup not confirmed")
    return process.returncode, bytes(output[0]), bytes(output[1])


def prepare_cli(root):
    require_hosted()
    archive = root / "asset.zip"
    digest = hashlib.sha256()
    size = 0
    end = time.monotonic() + 120
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(ASSET, timeout=30) as response, archive.open("wb") as output:
        while True:
            if time.monotonic() >= end:
                raise RuntimeError("oracle asset timeout")
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > 64 * 1024 * 1024:
                raise RuntimeError("oracle archive size limit")
            digest.update(chunk)
            output.write(chunk)
    if size != ASSET_SIZE or digest.hexdigest() != ASSET_SHA:
        raise RuntimeError("oracle fixed archive verification failed")
    exe = root / "cua-driver.exe"
    with zipfile.ZipFile(archive) as package:
        matches = [i for i in package.infolist() if PurePosixPath(i.filename.replace("\\", "/")).name == "cua-driver.exe" and not i.is_dir()]
        if len(matches) != 1 or matches[0].file_size > 128 * 1024 * 1024:
            raise RuntimeError("oracle executable inventory rejected")
        total = 0
        with package.open(matches[0]) as source, exe.open("wb") as output:
            while chunk := source.read(1024 * 1024):
                total += len(chunk)
                if total > 128 * 1024 * 1024:
                    raise RuntimeError("oracle executable limit")
                output.write(chunk)
    return exe


class OracleGateTest(unittest.TestCase):
    def test_health_timeout_reports_kind_and_owned_eof_without_payload(self):
        with tempfile.TemporaryDirectory() as tmp, patch("builtins.print") as emit:
            root = Path(tmp)
            with self.assertRaisesRegex(RuntimeError, "process timeout"):
                bounded_process([sys.executable, "-c", "import time;time.sleep(5)"],
                                env=os.environ.copy(), cwd=root, timeout=0.03,
                                diag_root=root, diag_kind="health", input_kind="unknown-fields")
            summary = json.loads(emit.call_args.args[0].split("CUA_ORACLE_HEALTH_DIAG ")[1])
            self.assertEqual(summary["input_kind"], "unknown-fields")
            self.assertTrue(summary["wait_confirmed"])
            self.assertTrue(summary["eof"])
            self.assertEqual(summary["stdout_captured_bytes"], 0)
            self.assertEqual(summary["stderr_captured_bytes"], 0)
            self.assertIn("kill", summary["parent_ms"])
        helper = (FIXTURES / "cua_health_summary.ps1").read_text(encoding="ascii")
        self.assertIn("Test-CuaHealthReport -Output $bytes", helper)
        self.assertIn("cua_fixture_utility.ps1", helper)

    def test_actor_utility_candidate_preserves_original_operations(self):
        source = (FIXTURES / "cua_cli_oracle_server.ps1").read_text(encoding="ascii")
        self.assertNotIn("Get-Command", source)
        loader = (FIXTURES / "cua_fixture_utility.ps1").read_text(encoding="ascii")
        self.assertIn("cua_fixture_utility.ps1", source)
        self.assertNotIn("Get-Command", loader)
        self.assertIn("Microsoft.PowerShell.Utility.psd1", loader)
        self.assertEqual(loader.count("Import-Module -Name $manifest"), 1)
        self.assertIn("$utf8 = New-Object Text.UTF8Encoding($false, $true)", source)
        self.assertIn("New-Object IO.Pipes.NamedPipeServerStream", source)
        for name in ("New-Object", "ConvertFrom-Json", "ConvertTo-Json", "Start-Sleep"):
            self.assertIn("'" + name + "'=", loader)
        self.assertNotIn("Set-ExecutionPolicy", loader)
        self.assertNotIn("$env:PSModulePath =", loader)

    def test_signature_candidate_has_no_global_lookup_or_policy_change(self):
        source = (FIXTURES / "cua_oracle_signature.ps1").read_text(encoding="ascii")
        self.assertNotIn("Get-Command", source)
        self.assertIn("Import-Module -Name $manifest -PassThru -ErrorAction Stop", source)
        self.assertIn("Microsoft.PowerShell.Security\\Get-AuthenticodeSignature -LiteralPath", source)
        self.assertNotIn("Set-ExecutionPolicy", source)
        self.assertNotIn("$env:PSModulePath =", source)
        self.assertIn("$signature.Status -ne 'Valid'", source)
        self.assertIn("$signer -cne 'Cua AI, Inc.'", source)

    def test_diagnostic_timeout_keeps_safe_stages_and_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp, patch("builtins.print") as emit:
            root = Path(tmp)
            (root / "diag-entry").write_text(str(621355968000000000 + time.time_ns() // 100), encoding="ascii")
            (root / "ps-version").write_text("5.1.26100.33822", encoding="ascii")
            (root / "diag-unknown").write_text("FAKE_PRIVATE_SENTINEL", encoding="ascii")
            with self.assertRaisesRegex(RuntimeError, "process timeout"):
                bounded_process([sys.executable, "-c", "import time;time.sleep(5)"],
                                env=os.environ.copy(), cwd=root, timeout=0.03, diag_root=root)
            summary = json.loads(emit.call_args.args[0].split("CUA_ORACLE_SIGNATURE_DIAG ")[1])
            self.assertTrue(summary["wait_confirmed"])
            self.assertTrue(summary["eof"])
            self.assertTrue(summary["stages"]["entry"])
            self.assertIn("deadline", summary["parent_ms"])
            self.assertIn("kill", summary["parent_ms"])
            self.assertFalse(summary["original_signature_path_acceptance"])
            self.assertNotIn("FAKE_PRIVATE_SENTINEL", json.dumps(summary))

    def test_fixture_capture_is_bounded_and_classifies_without_original(self):
        process = subprocess.Popen([sys.executable, "-c", "import sys;sys.stderr.buffer.write(b'ParserError FAKE_PRIVATE_SENTINEL'+b'x'*70000)"],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        capture = FixtureCapture(process)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        self.assertEqual(process.wait(timeout=3), 0)
        self.assertTrue(capture.finish())
        self.assertTrue(capture.overflow.is_set())
        self.assertLessEqual(len(capture.data[1]), 65536)
        self.assertTrue(capture.classification()["parsererror"])
        self.assertNotIn("FAKE_PRIVATE_SENTINEL", json.dumps(capture.classification()))

    def test_default_service_and_unbound_stop_fail_before_process(self):
        prefix = "\\\\.\\pipe\\" + PREFIX
        cases = [["serve"], ["call", "fixture", "{}"],
                 ["call", "fixture", "{}", "--socket", "\\\\.\\pipe\\cua-driver"],
                 ["stop", "--socket", prefix + "a" * 24],
                 ["call", "fixture", "{}", "--socket", prefix + "x" * 24]]
        with patch.object(subprocess, "Popen", side_effect=AssertionError("不可啟動")):
            for args in cases:
                with self.subTest(args=args), self.assertRaises(RuntimeError):
                    OfficialCliOracleTest.invoke(args)

    def test_non_hosted_supply_fails_before_network(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {"GITHUB_ACTIONS": "false"}), \
                patch.object(urllib.request, "build_opener", side_effect=AssertionError("不可下載")):
            with self.assertRaisesRegex(RuntimeError, "GitHub-hosted"):
                prepare_cli(Path(root))


@unittest.skipUnless(OPT_IN, "官方 binary oracle 僅 PR198 hosted Windows 明確 opt-in")
class OfficialCliOracleTest(unittest.TestCase):
    # 證據只涵蓋 inner CLI；不涵蓋外層 wrapper 的退出碼轉換、取消或回收。
    @classmethod
    def setUpClass(cls):
        require_hosted()
        cls.tmp = tempfile.TemporaryDirectory(prefix="cua-official-oracle-")
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.base = Path(cls.tmp.name)
        cls.pwsh = shutil.which(os.environ.get("TEST_POWERSHELL") or "pwsh")
        if not cls.pwsh:
            raise RuntimeError("oracle requires selected PowerShell")
        cls.env = scoped_env(cls.base)
        print("CUA_ORACLE_RUNNER_DIAG " + json.dumps(runner_summary(), sort_keys=True))
        cls.exe = prepare_cli(cls.base)
        signature_diag = cls.base / "signature-diag"
        signature_diag.mkdir()
        # 測試候選只匯入該 shell 固定內建 manifest；不宣稱原始自動搜尋已修。
        code, out, err = bounded_process([cls.pwsh, "-NoProfile", "-NonInteractive", "-File",
                                         str(FIXTURES / "cua_oracle_signature.ps1"), "-Executable", str(cls.exe),
                                         "-DiagRoot", str(signature_diag)],
                                        env=cls.env, cwd=cls.base, timeout=40, diag_root=signature_diag)
        if (code, out, err) != (0, b"signature-valid-cua-ai", b""):
            raise RuntimeError("oracle Authenticode/signer rejected; executable not run")
        code, out, err = cls.invoke(["--version"])
        if (code, out, err) != (0, b"cua-driver 0.73.7\n", b""):
            raise RuntimeError("oracle fixed executable version rejected")
        digest = hashlib.sha256()
        with cls.exe.open("rb") as source:
            while chunk := source.read(1024 * 1024):
                digest.update(chunk)
        print("CUA_ORACLE_EXE_SHA256=" + digest.hexdigest())

    @classmethod
    def invoke(cls, args):
        if args != ["--version"]:
            if not args or args[0] not in ("call", "stop") or args.count("--socket") != 1:
                raise RuntimeError("oracle command not allowed")
            pipe = args[args.index("--socket") + 1]
            prefix = "\\\\.\\pipe\\" + PREFIX
            suffix = pipe[len(prefix):]
            if not pipe.startswith(prefix) or len(suffix) != 24 or any(c not in "0123456789abcdef" for c in suffix):
                raise RuntimeError("oracle refuses default or non-fixture endpoint")
            if args[0] == "stop" and "--expected-pid" not in args:
                raise RuntimeError("oracle stop must be pid-bound")
        env = {**cls.env, "CUA_DRIVER_CLI_TELEMETRY_CHILD": "1"}
        return bounded_process([str(cls.exe), *args], env=env, cwd=cls.base)

    def setUp(self):
        if getattr(type(self), "startup_blocked", False):
            self.skipTest("首個 fixture startup 失敗後停止 replay；不是 conformance 通過")
        self.root = self.base / secrets.token_hex(8)
        self.root.mkdir()
        self.server = None
        self.addCleanup(self.cleanup_server)

    def start_server(self, case):
        if getattr(type(self), "startup_blocked", False):
            self.skipTest("首個 fixture startup 失敗後停止 replay")
        self.cleanup_server()
        self.server_root = self.root
        self.pipe = PREFIX + secrets.token_hex(12)
        self.endpoint = "\\\\.\\pipe\\" + self.pipe
        path = self.root / "case.json"
        path.write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")
        mark_parent(self.root, "spawn-before")
        self.server = subprocess.Popen([self.pwsh, "-NoProfile", "-NonInteractive", "-File",
                                        str(FIXTURES / "cua_cli_oracle_server.ps1"), "-Pipe", self.pipe,
                                        "-Root", str(self.root), "-CaseFile", str(path)],
                                       env=self.env, cwd=self.root, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        mark_parent(self.root, "spawn-after")
        self.capture = FixtureCapture(self.server)
        self.startup_failure = None
        end = time.monotonic() + 10
        while not (self.root / "ready").exists():
            if self.server.poll() is not None:
                self.startup_failure = "early-exit"
            elif self.capture.overflow.is_set():
                self.startup_failure = "capture-limit"
            elif time.monotonic() >= end:
                self.startup_failure = "ready-timeout"
            if self.startup_failure:
                mark_parent(self.root, "ready-deadline" if self.startup_failure == "ready-timeout" else "startup-failed")
                type(self).startup_blocked = True
                first = self.startup_failure
                self.cleanup_server()
                raise RuntimeError("oracle fixture startup: " + first)
            time.sleep(0.01)
        mark_parent(self.root, "ready-seen")
        self.pid = int((self.root / "pid").read_text(encoding="utf-8"))
        self.assertEqual(self.pid, self.server.pid)

    def cleanup_server(self):
        if self.server is None:
            return
        mark_parent(self.server_root, "stop-write-before")
        (self.server_root / "stop").write_text("stop", encoding="ascii")
        mark_parent(self.server_root, "stop-write-after")
        forced = False
        before = self.server.poll()
        pid = self.server.pid
        try:
            self.server.wait(timeout=3)
        except subprocess.TimeoutExpired:
            forced = True
            mark_parent(self.server_root, "kill")
            self.server.kill()
            self.server.wait(timeout=3)
        code = self.server.returncode
        mark_parent(self.server_root, "exit")
        eof = self.capture.finish()
        if eof:
            mark_parent(self.server_root, "streams-finished")
        print("CUA_ORACLE_FIXTURE_DIAG " + json.dumps({
            "reason": self.startup_failure or "ready", "pid": pid, "exit_before_cleanup": before,
            "exit_after_cleanup": code, "pid_file": (self.server_root / "pid").exists(),
            "ready_file": (self.server_root / "ready").exists(), **stage_summary(self.server_root, ACTOR_STAGES, ACTOR_FLAGS),
            "stdout_bytes": self.capture.counts[0], "stderr_bytes": self.capture.counts[1],
            "stderr_classes": self.capture.classification(), "overflow": self.capture.overflow.is_set(),
            "read_error": self.capture.error.is_set(), "eof": eof, "forced": forced}, sort_keys=True))
        self.server = None
        # 首個 startup error 已保存；回收診斷不能用第二個 assertion 蓋掉它。
        if self.startup_failure:
            if not eof:
                raise RuntimeError("oracle startup failed; stream cleanup unconfirmed")
            return
        self.assertFalse(forced, "fake server 已按 owned handle 回收，但未正常結束")
        self.assertEqual(code, 0)
        self.assertTrue(eof)
        self.assertFalse(self.capture.error.is_set())
        self.assertFalse(self.capture.overflow.is_set())
        self.assertEqual(self.capture.counts, [0, 0])

    def records(self):
        self.cleanup_server()
        return json.loads((self.root / "records.json").read_text(encoding="utf-8"))

    def call(self, params=None, tool="fixture", screenshot=None):
        args = ["call", tool, json.dumps(params or {}, ensure_ascii=False), "--socket", self.endpoint]
        if screenshot is not None:
            args += ["--screenshot-out-file", str(screenshot)]
        return self.invoke(args)

    def assert_cli_cleanup(self, records, named=False):
        sdk = [r for r in records if r["method"] == "session_end" and r.get("session_id", "").startswith("sdk-")]
        cli = [r for r in records if r["method"] == "session_end" and r.get("session_id", "").startswith("cli-")]
        self.assertEqual(len(sdk), 1)
        self.assertEqual(len(cli), 0 if named else 1)
        calls = [r for r in records if r["method"] == "call"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(len([r for r in records if r["method"] == "metadata"]), 1)
        call = calls[0]
        self.assertLess(records.index(sdk[0]), records.index(call))
        if cli:
            self.assertLess(records.index(call), records.index(cli[0]))
        self.assertEqual(call["client_kind"], "cli")
        self.assertEqual(call["observation_origin"], "direct")
        if named:
            self.assertEqual(call["session_id"], "cli-explicit")
        else:
            self.assertEqual(cli[0]["session_id"], call["session_id"])

    def test_stdout_stderr_exit_png_exact_bytes(self):
        cases = json.loads((FIXTURES / "cua_cli_contract_0737.json").read_text(encoding="utf-8"))["cases"]
        for case in [c for c in cases if "wire_result" in c]:
            with self.subTest(case=case["name"]):
                if (self.root / "case.json").exists():
                    self.root = self.base / secrets.token_hex(8)
                    self.root.mkdir()
                self.start_server(case)
                shot = self.root / "shot.png" if case.get("screenshot_requested") else None
                result = self.call(screenshot=shot)
                self.assertEqual(result, (case["exit"], case["stdout_utf8"].encode(), case["stderr_utf8"].encode()))
                if shot is not None:
                    self.assertEqual(shot.read_bytes(), bytes.fromhex(case["png_hex"]))
                self.assert_cli_cleanup(self.records())

    def test_page_float_unicode_and_inline_image_exact_bytes(self):
        cases = [
            ("page", {"action": "get_text"}, {"structuredContent": {"source": "ax"}, "content": [{"type": "text", "text": "Page body"}]},
             b'{\n  "source": "ax"\n}\nPage body\n'),
            ("fixture", {}, {"structuredContent": {"value": 1e-7}}, b'{\n  "value": 1e-7\n}\n'),
            ("fixture", {}, {"structuredContent": {"unicode": "中文😀"}}, '{\n  "unicode": "中文😀"\n}\n'.encode()),
            ("fixture", {}, {"structuredContent": {"snapshot_id": "s1"}, "content": [{"type": "image", "data": "QUJD", "mimeType": "image/png"}]},
             b'{\n  "screenshot_mime_type": "image/png",\n  "screenshot_png_b64": "QUJD",\n  "snapshot_id": "s1"\n}\n'),
        ]
        for tool, params, response, expected in cases:
            with self.subTest(tool=tool, expected=expected):
                if (self.root / "case.json").exists():
                    self.root = self.base / secrets.token_hex(8)
                    self.root.mkdir()
                self.start_server({"wire_result": {"ok": True, "result": response}})
                self.assertEqual(self.call(params, tool), (0, expected, b""))
                self.assert_cli_cleanup(self.records())

    def test_permission_refusal_does_not_retry(self):
        self.start_server({"permissions_pending": True, "wire_result": {"ok": False, "error": "permissions_pending", "exit_code": 75}})
        self.assertEqual(self.call(), (75, b"", b"permissions_pending\n"))
        self.assert_cli_cleanup(self.records())

    def test_named_default_and_reserved_args(self):
        for params, named in (({"session": "fixture-task"}, True), ({"session": "default"}, False),
                              ({"_session_id": "forged", "_approval": "forged", "value": "safe"}, False)):
            with self.subTest(named=named, params=params):
                if (self.root / "case.json").exists():
                    self.root = self.base / secrets.token_hex(8)
                    self.root.mkdir()
                self.start_server({"named_session": named, "wire_result": {"ok": True, "result": {"content": [{"type": "text", "text": "done"}]}}})
                self.assertEqual(self.call(params), (0, b"done\n", b""))
                records = self.records()
                self.assert_cli_cleanup(records, named)
                actual = next(r["args"] for r in records if r["method"] == "call")
                self.assertEqual(actual, {k: v for k, v in params.items() if not k.startswith("_")})

    def test_incompatible_metadata_blocks_call_exact_error(self):
        for field, label, version in (("contract_version", "contract", "0.9.0"),
                                      ("tools_list_schema_version", "tools-list schema", "1"),
                                      ("capability_version", "capability", "1"),
                                      ("mcp_protocol_version", "MCP protocol", "2025-06-18")):
            with self.subTest(field=field):
                if (self.root / "case.json").exists():
                    self.root = self.base / secrets.token_hex(8)
                    self.root.mkdir()
                self.start_server({"bad_field": field})
                result = self.call()
                expected = f"Cua Driver daemon on {self.endpoint} is incompatible: invalid daemon response: incompatible daemon: {label} version fixture-incompatible does not match SDK {version}\n".encode()
                self.assertEqual(result, (1, b"", expected))
                self.assertEqual([r["method"] for r in self.records()], ["metadata", "session_end"])

    def test_pid_bound_stop_success_and_mismatch(self):
        for mismatch in (False, True):
            with self.subTest(mismatch=mismatch):
                if (self.root / "case.json").exists():
                    self.root = self.base / secrets.token_hex(8)
                    self.root.mkdir()
                self.start_server({})
                expected_pid = self.pid + int(mismatch)
                result = self.invoke(["stop", "--socket", self.endpoint, "--expected-pid", str(expected_pid)])
                error = f"stop: daemon pid mismatch (expected {expected_pid}, found {self.pid})\n".encode() if mismatch else b""
                self.assertEqual(result, (int(mismatch), b"", error))
                if mismatch:
                    self.assertIsNone(self.server.poll(), "錯配 stop 不得終止 fake server")
                else:
                    self.assertEqual(self.server.wait(timeout=3), 0, "成功 stop 必須自行結束 fake server")
                records = self.records()
                self.assertEqual([r["method"] for r in records], ["shutdown_if_pid"])
                self.assertEqual(records[0]["args"], {"expected_pid": expected_pid})

    @staticmethod
    def owned_identity(process):
        # 只從 caller 自己 Popen 保留的 Windows handle 取值，不信 fixture 自報。
        import ctypes
        from ctypes import wintypes
        if process.poll() is not None:
            raise RuntimeError("owned fixture already exited")
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        kernel.GetProcessTimes.restype = wintypes.BOOL
        kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        kernel.ProcessIdToSessionId.restype = wintypes.BOOL
        handle = wintypes.HANDLE(int(process._handle))
        times = [wintypes.FILETIME() for _ in range(4)]
        session = wintypes.DWORD()
        image = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(image))
        if not (kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times))
                and kernel.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(size))
                and kernel.ProcessIdToSessionId(process.pid, ctypes.byref(session))):
            raise RuntimeError("owned fixture identity unavailable")
        created = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        return [str(process.pid), str(session.value), str(created), image.value]

    def rust_executable(self):
        value = os.environ.get("CUA_RUST_PROOF_EXE")
        if not value:
            self.skipTest("Rust proof 未在此 step 明確編譯；不是 production consumer")
        path = Path(value)
        self.assertTrue(path.is_absolute() and path.is_file())
        return str(path)

    def test_rust_minimal_codec_against_same_official_samples(self):
        rust = self.rust_executable()
        for value, golden in (({"z": 2, "a": 1}, b'{\n  "a": 1,\n  "z": 2\n}\n'),
                              ({"value": 1e-7}, b'{\n  "value": 1e-7\n}\n'),
                              ({"unicode": "中文😀"}, '{\n  "unicode": "中文😀"\n}\n'.encode())):
            with self.subTest(value=value):
                if (self.root / "case.json").exists():
                    self.root = self.base / secrets.token_hex(8)
                    self.root.mkdir()
                self.start_server({"wire_result": {"ok": True, "result": {"structuredContent": value}}})
                official = self.call()
                self.assertEqual(official, (0, golden, b""))
                proof = subprocess.run([rust, "codec"], input=json.dumps(value, ensure_ascii=False).encode(),
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20,
                                       env=self.env, cwd=self.root)
                self.assertEqual((proof.returncode, proof.stdout, proof.stderr), official)
                self.assert_cli_cleanup(self.records())

    def test_rust_actual_handle_owned_peer_and_zero_send_mismatch(self):
        rust = self.rust_executable()
        for mode in ("owned", "foreign-peer", "stale-creation"):
            with self.subTest(mode=mode):
                if (self.root / "case.json").exists():
                    self.root = self.base / secrets.token_hex(8)
                    self.root.mkdir()
                self.start_server({})
                foreign = None
                try:
                    owner = self.server
                    if mode == "foreign-peer":
                        foreign = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(20)"],
                                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                                   stderr=subprocess.DEVNULL, env=self.env)
                        owner = foreign
                    identity = self.owned_identity(owner)
                    if mode == "stale-creation":
                        identity[2] = str(int(identity[2]) + 1)
                    result = bounded_process([rust, "peer", self.endpoint, *identity], env=self.env, cwd=self.root)
                    expected = (0, b"verified-request-completed\n", b"") if mode == "owned" else (
                        65, b"", b"peer-mismatch\n" if mode == "foreign-peer" else b"identity-mismatch\n")
                    self.assertEqual(result, expected)
                    records = self.records()
                    self.assertEqual([r["method"] for r in records], ["metadata"] if mode == "owned" else [])
                finally:
                    if foreign is not None:
                        if foreign.poll() is None:
                            foreign.kill()
                        foreign.wait(timeout=3)

    def test_health_raw_bytes_then_existing_memory_summary(self):
        report = {"schema_version": "1", "platform": "win32", "driver_version": "0.73.7", "overall": "ok",
                  "build": {"version": "0.73.7", "git_sha": "fb3fb6b9a05ac64c9a3775e226814aab2718a0c9", "exe_sha256": "a" * 64},
                  "checks": [{"name": name, "status": "pass", "message": "fixture"}
                             for name in ("binary_version", "platform_supported", "session_active")]}
        self.start_server({"wire_result": {"ok": True, "result": {"structuredContent": report}}})
        params = {"include": ["binary_version", "platform_supported", "session_active"]}
        code, out, err = self.call(params, "health_report")
        expected = (json.dumps(report, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode()
        self.assertEqual((code, out, err), (0, expected, b""))
        records = self.records()
        self.assert_cli_cleanup(records)
        self.assertEqual(next(r["args"] for r in records if r["method"] == "call"), params)
        probe = Path(__file__).resolve().parents[1] / "skills/remote-access/scripts/remote_access_cua_probe.ps1"
        script = FIXTURES / "cua_health_summary.ps1"
        for kind, payload, verdict in (("official-report", out, b"ok"),
                                        ("unknown-fields", b'{"FAKE_TITLE_SENTINEL":"unknown"}', b"invalid"),
                                        ("invalid-utf8", b"\xffFAKE_TITLE_SENTINEL", b"invalid")):
            self.assertLess(len(payload), 65536)
            diag = self.root / ("health-" + kind)
            diag.mkdir()
            result = bounded_process([self.pwsh, "-NoProfile", "-NonInteractive", "-File", str(script),
                                      "-Root", str(diag), "-Probe", str(probe), "-InputKind", kind],
                                     env={**self.env, "ORACLE_HEALTH_BYTES": base64.b64encode(payload).decode()},
                                     cwd=self.root, diag_root=diag, diag_kind="health", input_kind=kind)
            self.assertEqual(result, (0, verdict, b""))
        for path in self.root.rglob("*"):
            if path.is_file():
                self.assertNotIn(path.suffix, (".out", ".err"))
                self.assertNotIn(b"FAKE_TITLE_SENTINEL", path.read_bytes())


if __name__ == "__main__":
    unittest.main()

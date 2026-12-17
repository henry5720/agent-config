"""實跑同一份 memory probe，只接 Python fixture，不啟動 Driver／桌面服務。"""
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

PROBE = Path(__file__).resolve().parents[1] / "skills/remote-access/scripts/remote_access_cua_probe.ps1"
PWSH = os.environ.get("TEST_POWERSHELL") or shutil.which("pwsh")
SENTINEL = "PRIVATE_TITLE_195_中文"
FAKE = r'''
import json, os, sys, time
from pathlib import Path
Path("pid").write_text(str(os.getpid()))
assert sys.argv[1:] == ["health_report"]
mode = os.environ["CUA_HEALTH_TEST"]
raw_input = sys.stdin.buffer.read()
if mode == "stdin-diagnostic":
    Path("fixed-stdin.hex").write_text(raw_input.hex(), encoding="ascii")
    print("{}")
    sys.exit(0)
# 固定官方 cli.rs:6295-6307：先 trim，再只移除單一開頭 UTF-8 BOM。
parsed_input = raw_input.decode("utf-8").strip().removeprefix("\ufeff")
assert json.loads(parsed_input) == {"include": ["binary_version", "platform_supported", "session_active"]}
sentinel = os.environ["CUA_HEALTH_SENTINEL"]
if mode in ("flood", "stderr-flood", "timeout"):
    if mode == "timeout":
        print(sentinel, flush=True)
        time.sleep(60)
    stream = sys.stderr if mode == "stderr-flood" else sys.stdout
    while True:
        stream.write(sentinel * 4096)
        stream.flush()
report = {"schema_version": "1", "platform": "win32", "driver_version": "0.73.7", "overall": "ok",
          "checks": [{"name": name, "status": "pass", "message": sentinel}
                     for name in ("binary_version", "platform_supported", "session_active")]}
if mode == "official" or mode.startswith("build-"):
    report["build"] = {"version": "0.73.7", "git_sha": "fb3fb6b9a05ac64c9a3775e226814aab2718a0c9",
                       "exe_sha256": "a" * 64}
if mode == "build-empty": report["build"].update(git_sha="", exe_sha256="")
if mode == "build-unknown": report["build"]["secret"] = sentinel
if mode == "build-type": report["build"]["version"] = True
if mode == "build-version": report["build"]["version"] = "0.0.1"
if mode == "build-sha": report["build"]["git_sha"] = sentinel
if mode == "build-hash": report["build"]["exe_sha256"] = sentinel
if mode == "build-null": report["build"] = None
if mode == "build-array": report["build"] = [report["build"]]
if mode in ("valid-skipped", "official", "build-empty"):
    report["checks"].extend({"name": name, "status": "skip", "message": sentinel}
                            for name in ("bundle_identity", "tcc_accessibility", "tcc_screen_recording",
                                         "ax_capability", "screen_capture_capability"))
index = int(os.environ["CUA_HEALTH_CHECK_INDEX"])
if mode == "missing": report["checks"].pop(index)
if mode == "duplicate": report["checks"].append(report["checks"][0])
if mode == "failed": report["checks"][index]["status"] = "fail"
if mode == "skip": report["checks"][index]["status"] = "skip"
if mode == "schema": report["schema_version"] = 1
if mode == "platform": report["platform"] = "linux"
if mode == "overall": report["overall"] = "failed"
if mode == "overall-type": report["overall"] = True
if mode == "unknown": report["secret"] = sentinel
if mode == "unexpected-check": report["checks"].append({"name": "windows", "status": "pass", "message": sentinel})
if mode == "unexpected-probe": report["checks"].append({"name": "ax_capability", "status": "pass", "message": sentinel})
if mode == "bad-json": print(sentinel)
elif mode == "utf8": sys.stdout.buffer.write(b"\xff")
else: print(json.dumps(report))
if mode in ("stderr", "exit"):
    sys.stderr.write(sentinel)
if mode == "exit": sys.exit(47)
'''


def ps_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


class FixedInputParserTest(unittest.TestCase):
    def test_fake_accepts_single_bom_like_fixed_official_cli(self):
        payload = b'{"include":["binary_version","platform_supported","session_active"]}'
        for prefix, accepted in ((b"", True), (b"\xef\xbb\xbf", True),
                                 (b" \r\n\xef\xbb\xbf", True), (b"\xef\xbb\xbf" * 2, False)):
            with self.subTest(prefix=prefix), tempfile.TemporaryDirectory() as tmp:
                fixture = Path(tmp) / "call"
                fixture.write_text(FAKE, encoding="utf-8")
                result = subprocess.run([sys.executable, str(fixture), "health_report"], cwd=tmp,
                                        input=prefix + payload,
                                        env={**os.environ, "CUA_HEALTH_TEST": "official",
                                             "CUA_HEALTH_SENTINEL": SENTINEL, "CUA_HEALTH_CHECK_INDEX": "0",
                                             "PYTHONIOENCODING": "utf-8"},
                                        capture_output=True, timeout=10)
                if accepted:
                    self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                    self.assertEqual(json.loads(result.stdout)["build"]["version"], "0.73.7")
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, b"")


@unittest.skipUnless(PWSH, "沒有 PowerShell；CI 的 TEST_POWERSHELL 必須實跑")
class HealthProbeTest(unittest.TestCase):
    def test_shared_pure_validator_returns_only_fixed_codes(self):
        report = {"schema_version": "1", "platform": "win32", "driver_version": "0.73.7", "overall": "ok",
                  "checks": [{"name": name, "status": "pass", "message": SENTINEL}
                             for name in ("binary_version", "platform_supported", "session_active")]}
        cases = ((json.dumps(report).encode(), b"ok"),
                 (json.dumps({**report, "title": SENTINEL}).encode(), b"invalid"),
                 (json.dumps({**report, "checks": []}).encode(), b"checks"),
                 (b"\xff" + SENTINEL.encode(), b"invalid"))
        for payload, verdict in cases:
            with self.subTest(verdict=verdict), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                script = root / "pure.ps1"
                script.write_text(f". {ps_quote(PROBE)}\n"
                                  "$bytes = [Convert]::FromBase64String($env:CUA_PURE_BYTES)\n"
                                  "[Console]::Out.Write([string](Test-CuaHealthReport -Output $bytes))\n", encoding="ascii")
                result = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", str(script)],
                                        env={**os.environ, "CUA_PURE_BYTES": base64.b64encode(payload).decode()},
                                        capture_output=True, timeout=10)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, verdict, b""))
                self.assertEqual({p.name for p in root.iterdir()}, {"pure.ps1"})
                self.assertNotIn(SENTINEL.encode(), script.read_bytes())

    def run_probe(self, mode, expected, index=0):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "call").write_text(FAKE, encoding="utf-8")
            script = root / "fixture.ps1"
            script.write_text(
                f". {ps_quote(PROBE)}\n"
                f"Set-Location -LiteralPath {ps_quote(root)}\n"
                f"$result = Invoke-CuaHealth -Executable {ps_quote(sys.executable)} -TimeoutMs 1000 -Limit 16384\n"
                "[Console]::Out.WriteLine($result)\n"
                "$id = [int][IO.File]::ReadAllText((Join-Path (Get-Location).Path 'pid'))\n"
                "if (Get-Process -Id $id -ErrorAction SilentlyContinue) { exit 9 }\n",
                encoding="utf-8-sig")
            result = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", str(script)],
                                    env={**os.environ, "CUA_HEALTH_TEST": mode,
                                         "CUA_HEALTH_SENTINEL": SENTINEL, "CUA_HEALTH_CHECK_INDEX": str(index),
                                         "PYTHONIOENCODING": "utf-8"},
                                    capture_output=True, timeout=25)
            self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
            self.assertEqual(result.stdout.decode().strip(), expected)
            self.assertEqual(result.stderr, b"")
            expected_files = {"call", "fixture.ps1", "pid"}
            if mode == "stdin-diagnostic":
                expected_files.add("fixed-stdin.hex")
                raw = bytes.fromhex((root / "fixed-stdin.hex").read_text(encoding="ascii"))
                expected = b'{"include":["binary_version","platform_supported","session_active"]}'
                self.assertIn(raw, (expected, b"\xef\xbb\xbf" + expected))
                print("CUA_FIXED_STDIN_PREFIX=" + ("UTF8_BOM" if raw.startswith(b"\xef\xbb\xbf") else "NO_BOM"))
            self.assertEqual({p.name for p in root.iterdir()}, expected_files)
            for path in root.iterdir():
                self.assertNotIn(SENTINEL.encode(), path.read_bytes())

    def test_valid_health_returns_only_fixed_summary(self):
        self.run_probe("valid", "ok")
        self.run_probe("valid-skipped", "ok")

    def test_fixed_official_0737_report_includes_build(self):
        self.run_probe("official", "ok")
        self.run_probe("build-empty", "ok")

    def test_fixed_nonsecret_stdin_encoding_diagnostic(self):
        self.run_probe("stdin-diagnostic", "invalid")

    def test_untrusted_payloads_never_echo_or_persist(self):
        for mode in ("bad-json", "utf8", "schema", "platform", "overall", "overall-type", "unknown", "duplicate",
                     "unexpected-check", "unexpected-probe", "build-unknown", "build-type", "build-version",
                     "build-sha", "build-hash", "build-null", "build-array"):
            with self.subTest(mode=mode):
                self.run_probe(mode, "invalid")

    def test_each_required_check_must_pass(self):
        for mode in ("missing", "failed", "skip"):
            for index in range(3):
                with self.subTest(mode=mode, index=index):
                    self.run_probe(mode, "checks", index)

    def test_exit_stderr_timeout_and_output_limit_reap_owned_process(self):
        for mode, expected in (("exit", "exit"), ("stderr", "stderr"), ("timeout", "timeout"),
                               ("flood", "limit"), ("stderr-flood", "limit")):
            with self.subTest(mode=mode):
                self.run_probe(mode, expected)


if __name__ == "__main__":
    unittest.main()

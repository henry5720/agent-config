"""只跑桌面 runner 的 locator；暫存 LOCALAPPDATA、假版本查詢，不起 daemon／task。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "remote-access" / "scripts"
sys.path.insert(0, str(SCRIPTS))
from remote_access_cua import DRIVER_LOCATOR, RUNNER

PWSH = os.environ.get("TEST_POWERSHELL") or shutil.which("pwsh")


@unittest.skipUnless(PWSH, "沒有 PowerShell")
class CuaDriverTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.root = self.home / "Programs" / "Cua" / "dotfiles-driver"
        self.official = self.home / "Programs" / "Cua" / "cua-driver" / "bin" / "cua-driver.exe"
        self.pointer = self.root / "current.json"
        self.env = {**os.environ, "HOME": str(self.home), "USERPROFILE": str(self.home),
                    "LOCALAPPDATA": str(self.home), "PROCESSOR_ARCHITECTURE": "AMD64",
                    "LOCATOR_ROOT": str(self.home)}
        # Native Windows 不用空字串模擬不存在的 WOW64 override；只在 ARM64 案例明確設定。
        self.env.pop("PROCESSOR_ARCHITEW6432", None)

    def file(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("fixture, not executable", encoding="ascii")
        return path

    def selected(self, arch="x86_64"):
        self.pointer.parent.mkdir(parents=True, exist_ok=True)
        self.pointer.write_text(json.dumps({"version": "0.73.7", "arch": arch}), encoding="ascii")
        return self.file(self.root / "releases" / f"0.73.7-windows-{arch}" / "cua-driver.exe")

    def ps(self, body):
        script = self.home / "locator.ps1"
        script.write_text(DRIVER_LOCATOR + "\n" + body, encoding="ascii")
        return subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", str(script)],
                              capture_output=True, text=True, encoding="utf-8", env=self.env, timeout=30)

    def resolve(self, version="cua-driver 0.73.7", before=""):
        self.env["LOCATOR_VERSION"] = version
        return self.ps(r'''
function Read-CuaDriverVersion([string]$exe) {
  Add-Content -LiteralPath (Join-Path $env:LOCATOR_ROOT 'calls') -Value $exe
  return $env:LOCATOR_VERSION
}
''' + before + r'''
try { 'SELECTED=' + (Resolve-CuaDriver); exit 0 }
catch { 'ERROR=' + $_.Exception.Message; exit 1 }
''')

    def calls(self):
        path = self.home / "calls"
        return path.read_text().splitlines() if path.exists() else []

    def test_fixture_preserves_architecture_without_wow64_override(self):
        self.assertFalse("PROCESSOR_ARCHITEW6432" in self.env, "WOW64 override must be absent, not empty")
        result = self.ps(r'''
if ($env:PROCESSOR_ARCHITECTURE -ne 'AMD64') {
  throw "Fixture architecture lost: <$env:PROCESSOR_ARCHITECTURE>"
}
if ((Get-CuaDriverArch) -ne 'x86_64') { throw 'Native architecture fallback failed' }
''')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_official_wins_even_with_invalid_pointer_and_different_version(self):
        self.selected()
        self.pointer.write_text("not JSON")
        self.file(self.official)
        result = self.resolve(version="cua-driver 99.1.0")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual([Path(p) for p in self.calls()], [self.official])
        self.assertIn(str(self.official), result.stdout)

    def test_missing_official_uses_only_selected_release(self):
        expected = self.selected()
        self.official.parent.mkdir(parents=True)  # 只有官方目錄，不當成已安裝 executable
        self.file(self.root / "releases" / "999.0.0-windows-x86_64" / "cua-driver.exe")
        result = self.resolve()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual([Path(p) for p in self.calls()], [expected])

    def test_missing_or_damaged_pointer_is_not_guessed(self):
        for raw in (None, "{broken", "null", "[]", "\"0.73.7\""):
            with self.subTest(raw=raw):
                self.pointer.parent.mkdir(parents=True, exist_ok=True)
                if raw is None:
                    self.pointer.unlink(missing_ok=True)
                else:
                    self.pointer.write_text(raw)
                result = self.resolve()
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("ERROR=", result.stdout)
                self.assertEqual(self.calls(), [])

    def test_raw_pointer_root_is_object_before_version_query(self):
        expected = self.selected()
        obj = json.dumps({"version": "0.73.7", "arch": "x86_64"})
        for prefix in ("", " \t\r\n "):
            for raw, exit_code, query_count in ((obj, 0, 1), (f"[{obj}]", 1, 0), ("[]", 1, 0)):
                with self.subTest(prefix=repr(prefix), raw=raw):
                    (self.home / "calls").unlink(missing_ok=True)
                    self.pointer.write_text(prefix + raw, encoding="ascii")
                    result = self.resolve()
                    self.assertEqual((result.returncode, len(self.calls())), (exit_code, query_count),
                                     result.stdout + result.stderr)
                    if exit_code == 0:
                        self.assertEqual([Path(p) for p in self.calls()], [expected])
                    else:
                        self.assertIn("Invalid Cua Driver current.json", result.stdout)

    def test_illegal_pointer_fields_are_rejected_before_execution(self):
        invalid = [
            {"version": "../0.73.7", "arch": "x86_64"},
            {"version": "C:\\other\\driver.exe", "arch": "x86_64"},
            {"version": "0.73.7\n", "arch": "x86_64"},
            {"version": "0.73", "arch": "x86_64"},
            {"version": 73, "arch": "x86_64"},
            {"version": ["0.73.7"], "arch": "x86_64"},
            {"version": "0.73.7", "arch": "../arm64"},
            {"version": "0.73.7", "arch": "AMD64"},
            {"version": "0.73.7", "arch": "x86_64", "path": "C:\\other.exe"},
            {"version": "0.73.7"},
        ]
        self.pointer.parent.mkdir(parents=True)
        for value in invalid:
            with self.subTest(value=value):
                self.pointer.write_text(json.dumps(value))
                result = self.resolve()
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("Invalid Cua Driver current.json", result.stdout)
                self.assertEqual(self.calls(), [])

    def test_arch_mismatch_and_unsupported_host_are_errors(self):
        self.selected("arm64")
        result = self.resolve()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("architecture mismatch", result.stdout)
        self.env["PROCESSOR_ARCHITECTURE"] = "x86"
        result = self.resolve()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("Unsupported Windows architecture", result.stdout)
        self.assertEqual(self.calls(), [])

    def test_arm64_os_under_emulated_process_uses_native_arch(self):
        expected = self.selected("arm64")
        self.env["PROCESSOR_ARCHITEW6432"] = "ARM64"
        result = self.resolve()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual([Path(p) for p in self.calls()], [expected])

    def test_missing_selected_executable_is_an_error(self):
        self.selected().unlink()
        result = self.resolve()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("executable is missing", result.stdout)
        self.assertEqual(self.calls(), [])

    def test_selected_executable_version_must_match_exactly(self):
        self.selected()
        for version in ("cua-driver 0.73.70", "cua-driver 9.0.73.7", "cua-driver 1.0.0"):
            with self.subTest(version=version):
                result = self.resolve(version=version)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("version mismatch", result.stdout)

    def test_official_permission_or_execution_errors_never_fall_back(self):
        self.selected()
        self.file(self.official)
        for before in (
            "function Test-CuaDriverFile([string]$path) { throw 'Official junction access denied' }",
            "function Read-CuaDriverVersion([string]$exe) { throw 'Official executable cannot run' }",
        ):
            with self.subTest(before=before):
                result = self.resolve(before=before)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("Official", result.stdout)
                self.assertEqual(self.calls(), [])

    def test_pair_archive_mock_does_not_capture_producer_root_parameter(self):
        self.env["PAIR_SCRIPT"] = str(Path(__file__).with_name("cua_driver_pair.ps1"))
        result = self.ps(r'''
$ErrorActionPreference = 'Stop'
$script:fixtureRoot = $env:LOCATOR_ROOT
$script:requested = '0.73.7'
$script:fixtureVersion = '0.73.7'
[IO.File]::WriteAllText((Join-Path $script:fixtureRoot '0.73.7.exe'), 'fixture')
$tokens = $null; $errors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile($env:PAIR_SCRIPT, [ref]$tokens, [ref]$errors)
$mock = @($ast.FindAll({ param($node)
  $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Expand-Archive'
}, $true))[0]
. ([scriptblock]::Create($mock.Extent.Text))
function Expected { param($exe, $arguments, $version) }
function Simulate-Publisher([string]$root) {
  Expand-Archive -DestinationPath (Join-Path $root 'stage')
}
$managed = Join-Path $script:fixtureRoot 'managed'
Simulate-Publisher $managed
$exe = Join-Path $managed 'stage/cua-driver-rs-0.73.7-windows-x86_64/cua-driver.exe'
if ([IO.File]::ReadAllText($exe) -ne 'fixture') { throw 'Fixture package not created' }
''')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_version_invocation_checks_exit_status_and_output(self):
        result = self.ps(r'''
function fake-driver { param($arg)
  if ($arg -ne '--version') { throw 'unexpected argument' }
  $global:LASTEXITCODE = 0
  'cua-driver 0.73.7'
}
if ((Read-CuaDriverVersion fake-driver) -ne 'cua-driver 0.73.7') { exit 1 }
foreach ($mode in 'exit', 'empty', 'invalid', 'throw') {
  $script:mode = $mode
  function fake-driver {
    if ($script:mode -eq 'throw') { throw 'cannot execute' }
    if ($script:mode -eq 'exit') { $global:LASTEXITCODE = 1; '0.73.7'; return }
    if ($script:mode -eq 'invalid') { 'unknown version' }
  }
  $failed = $false
  try { $null = Read-CuaDriverVersion fake-driver } catch { $failed = $true }
  if (-not $failed) { throw "version mode $mode accepted" }
}
''')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_real_non_executable_is_rejected(self):
        path = self.file(self.home / "not-a-driver.exe")
        self.env["LOCATOR_EXE"] = str(path)
        result = self.ps(r'''
try { $null = Read-CuaDriverVersion $env:LOCATOR_EXE; exit 1 } catch { exit 0 }
''')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class CuaRunnerSourceTest(unittest.TestCase):
    def test_locator_runs_only_in_existing_desktop_runner(self):
        self.assertTrue(RUNNER.isascii())
        self.assertLess(RUNNER.index("IsInRole"), RUNNER.index("$cua = Resolve-CuaDriver"))
        self.assertEqual(RUNNER.count("$cua = Resolve-CuaDriver"), 2)
        self.assertIn("driver-error", RUNNER)
        self.assertNotIn("Install-", DRIVER_LOCATOR)
        self.assertNotIn("Start-Process", DRIVER_LOCATOR)

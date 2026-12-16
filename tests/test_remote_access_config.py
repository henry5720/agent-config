"""私人服務配置：選檔、離線驗證與安全錯誤；不連真實裝置。"""
import copy
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "remote-access"
ENTRY = SKILL / "scripts" / "remote-access"
EXAMPLE = SKILL / "services.example.yaml"


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.config = self.home / ".config" / "remote-access" / "services.yaml"
        self.bin = self.home / "bin"
        self.bin.mkdir()
        self.calls = self.home / "calls"
        for name in ("ssh", "sftp", "curl", "tailscale"):
            fake = self.bin / name
            fake.write_text('#!/bin/sh\nprintf called >> "$FAKE_CALLS"\nexit 99\n')
            fake.chmod(0o755)
        self.env = {**os.environ, "HOME": str(self.home), "PATH": f"{self.bin}:{os.environ['PATH']}",
                    "FAKE_CALLS": str(self.calls)}
        self.env.pop("REMOTE_ACCESS_SERVICES", None)
        self.env.pop("XDG_CONFIG_HOME", None)
        self.data = yaml.safe_load(EXAMPLE.read_text())

    def run_cli(self, *args):
        result = subprocess.run([sys.executable, str(ENTRY), *args], env=self.env,
                                capture_output=True, text=True, timeout=10)
        self.assertFalse(self.calls.exists(), "配置驗證前呼叫了外部服務")
        return result

    def write(self, data=None, path=None):
        path = path or self.config
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(self.data if data is None else data), encoding="utf-8")
        return path

    def test_old_modes_require_explicit_migration_without_rewriting(self):
        for old, new in (("serve", "tailscale-serve"), ("forward", "ssh-forward")):
            for override in (False, True):
                with self.subTest(old=old, override=override):
                    data = copy.deepcopy(self.data)
                    svc = data["services"]["windows-mcp"]
                    if override:
                        svc["hosts"] = {"test-host": {"mode": old}}
                    else:
                        svc["mode"] = old
                    self.write(data)
                    before = self.config.read_bytes()
                    result = self.run_cli("config", "check")
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(new, result.stderr)
                    self.assertIn("明確", result.stderr)
                    self.assertEqual(self.config.read_bytes(), before)

    def test_no_config_fails_without_example_fallback(self):
        for args in (("config", "check"), ("up", "windows-mcp", "box"), ("mcp", "windows-mcp")):
            with self.subTest(args=args):
                result = self.run_cli(*args)
                self.assertEqual(result.returncode, 1)
                self.assertIn("找不到服務配置", result.stderr)
                self.assertEqual(result.stdout, "")

    def test_example_is_valid_only_when_explicitly_selected(self):
        result = self.run_cli("config", "check", "--file", str(EXAMPLE))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("3 個服務", result.stdout)
        self.assertFalse(self.config.exists())

    def test_constructor_errors_never_disclose_private_scalars(self):
        self.config.parent.mkdir(parents=True)
        for scalar in ("!!int SECRET_SENTINEL", "!!float SECRET_SENTINEL", "!!timestamp 2026-99-99"):
            with self.subTest(scalar=scalar):
                self.config.write_text(f"services: {scalar}\n")
                result = self.run_cli("config", "check")
                self.assertEqual(result.returncode, 1)
                self.assertIn("服務配置錯誤", result.stderr)
                self.assertNotIn("SECRET_SENTINEL", result.stdout + result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    def test_ps_rejects_bad_config_before_any_ssh_even_with_records(self):
        ssh = self.home / ".ssh" / "config"
        ssh.parent.mkdir()
        ssh.write_text("Host box\n  HostName box.example.test\n")
        record = self.home / ".local" / "state" / "remote-access" / "connected"
        for populated in (False, True):
            if populated:
                record.parent.mkdir(parents=True, exist_ok=True)
                record.write_text("windows-mcp box\n")
            for exists in (False, True):
                self.config.unlink(missing_ok=True)
                if exists:
                    self.config.parent.mkdir(parents=True, exist_ok=True)
                    self.config.write_text("services: []\n")
                for args in (("ps",), ("ps", "windows-mcp", "box")):
                    with self.subTest(populated=populated, exists=exists, args=args):
                        self.calls.unlink(missing_ok=True)
                        result = self.run_cli(*args)
                        self.assertEqual(result.returncode, 1)
                        self.assertIn("服務配置錯誤", result.stderr)

    def test_explicit_file_wins_over_nondefault_xdg(self):
        self.write()
        self.env["XDG_CONFIG_HOME"] = str(self.home / "different-xdg")
        self.env["REMOTE_ACCESS_SERVICES"] = str(self.config)
        result = self.run_cli("config", "check")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(self.config), result.stdout)

    def test_default_home_config(self):
        self.write()
        result = self.run_cli("config", "check")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(self.config), result.stdout)

    def test_xdg_config_home(self):
        root = self.home / "xdg"
        self.write(path=root / "remote-access" / "services.yaml")
        self.env["XDG_CONFIG_HOME"] = str(root)
        self.assertEqual(self.run_cli("config", "check").returncode, 0)

    def test_explicit_file_replaces_default_without_merging(self):
        self.write()
        explicit = self.write({"services": {"only-cua": {"mode": "herdr"}}}, self.home / "explicit.yaml")
        self.env["REMOTE_ACCESS_SERVICES"] = str(explicit)
        result = self.run_cli("config", "check")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("1 個服務", result.stdout)
        self.assertNotIn("3 個服務", result.stdout)

    def test_missing_or_invalid_explicit_file_never_falls_back(self):
        self.write()
        path = self.home / "explicit.yaml"
        self.env["REMOTE_ACCESS_SERVICES"] = str(path)
        self.assertEqual(self.run_cli("config", "check").returncode, 1)
        path.write_text("services: [SECRET_SENTINEL\n")
        result = self.run_cli("config", "check")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("SECRET_SENTINEL", result.stdout + result.stderr)
        self.assertIn("YAML 格式錯誤", result.stderr)

    def test_unknown_fields_and_invalid_values_fail_before_host_io(self):
        changes = [
            ("mode", "unsupported"), ("port", 0), ("port", True),
            ("local_port", 99999), ("allow", []), ("allow", "controller"),
            ("needs_desktop", "yes"), ("mdoe", "forward"),
            ("key", {"value": "SECRET_SENTINEL"}),
            ("verify", {"expect_without": 999}),
            ("start", [{"task": {"name": "bad name"}}]),
            ("stop", {"keep_running": "false"}),
        ]
        for key, value in changes:
            with self.subTest(key=key, value=value):
                data = copy.deepcopy(self.data)
                data["services"]["windows-mcp"][key] = value
                self.write(data)
                result = self.run_cli("up", "windows-mcp", "box")
                self.assertEqual(result.returncode, 1)
                self.assertIn("服務配置錯誤", result.stderr)
                self.assertNotIn("SECRET_SENTINEL", result.stdout + result.stderr)

    def test_invalid_host_override_fails_offline(self):
        svc = self.data["services"]["windows-mcp"]
        svc["hosts"] = {"test-host": {"mode": "ssh-forward", "local_port": 0}}
        self.write()
        result = self.run_cli("config", "check")
        self.assertEqual(result.returncode, 1)
        self.assertIn("hosts.test-host.local_port", result.stderr)

    def test_partial_host_override_keeps_existing_field_replacement(self):
        self.data["services"]["windows-mcp"]["hosts"] = {
            "test-host": {"mode": "ssh-forward", "start": [{"task": {"name": "temporary", "keep": False}}]}}
        self.write()
        self.assertEqual(self.run_cli("config", "check").returncode, 0)

    def test_duplicate_keys_are_rejected(self):
        self.config.parent.mkdir(parents=True)
        self.config.write_text("services:\n  cua: {mode: herdr}\n  cua: {mode: tailscale-serve}\n")
        result = self.run_cli("config", "check")
        self.assertEqual(result.returncode, 1)
        self.assertIn("唯一字串", result.stderr)

    def test_empty_or_wrong_root_is_rejected(self):
        for data in (None, [], {}, {"services": []}, {"services": {}}, {"services": {"cua": {"mode": "herdr"}}, "unknown": True}):
            with self.subTest(data=data):
                self.config.parent.mkdir(parents=True, exist_ok=True)
                self.config.write_text(yaml.safe_dump(data))
                self.assertEqual(self.run_cli("config", "check").returncode, 1)

    def test_config_help_needs_no_private_file(self):
        result = self.run_cli("config", "--help")
        self.assertEqual(result.returncode, 0)
        self.assertIn("不讀 key 或連線", result.stdout)


if __name__ == "__main__":
    unittest.main()

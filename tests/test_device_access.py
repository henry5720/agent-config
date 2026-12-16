"""新裝置入口明確選機；SSH 名錄只讀 Include，不執行條件指令。"""
import importlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills/remote-access/scripts"
ENTRY = ROOT / "skills/device-access/scripts/device-access"
sys.path.insert(0, str(SCRIPTS))
import remote_access_mcp as gateway


class DeviceRouteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = patch.object(gateway.ras, "state_dir", return_value=Path(self.tmp.name))
        p.start()
        self.addCleanup(p.stop)
        self.svc = yaml.safe_load((ROOT / "skills/remote-access/services.example.yaml").read_text(encoding="utf-8"))["services"]["windows-mcp"]

    def test_device_entry_is_separate_and_legacy_stays(self):
        self.assertTrue(ENTRY.is_file())
        self.assertTrue((SCRIPTS / "remote-access").is_file())

    def test_missing_target_never_discovers_or_selects_a_sole_remote(self):
        with patch.object(gateway.Proxy, "guarded", side_effect=AssertionError("不可代選")):
            with self.assertRaises(gateway.ToolError):
                gateway.Proxy("windows-mcp", self.svc, strict=True).pick(None)

    def test_new_entry_never_uses_legacy_hostname_heuristic(self):
        with patch.object(gateway.ras, "ssh_hosts", side_effect=AssertionError("不可猜 alias")), \
                patch.object(gateway.socket, "gethostname", side_effect=AssertionError("不可猜 hostname")):
            self.assertEqual(gateway.Proxy("windows-mcp", self.svc, strict=True).local_hosts(), [])

    def test_same_hostname_does_not_authorize_a_different_ssh_alias(self):
        proxy = gateway.Proxy("windows-mcp", self.svc, strict=True)
        with patch.object(gateway.ras, "ssh_hosts", return_value=["desk-a", "desk-b"]), \
                patch.object(gateway.ras, "recorded", return_value=[("windows-mcp", "desk-a")]), \
                patch.object(gateway.ras, "ssh_hostname", side_effect=AssertionError("不可按 hostname 合併")), \
                patch.object(gateway.ras, "running", side_effect=AssertionError("尚未 up 不可連線")):
            available, down = proxy.discover("desk-b")
        self.assertEqual(available, {})
        self.assertIn("還沒 up", down["desk-b"])


class SshInventoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.root = self.home / ".ssh"
        self.root.mkdir()
        self.path = self.root / "config"

    def inventory(self):
        module = importlib.import_module("remote_access_ssh")
        with patch("subprocess.run", side_effect=AssertionError("列舉不可執行 Match exec／ssh -G")), \
                patch.object(Path, "home", return_value=self.home):
            return module.inventory(self.path)

    def test_include_glob_relative_quotes_and_cycle_are_safe(self):
        sub = self.root / "parts 空 白"
        sub.mkdir()
        self.path.write_text('Host desk local\nInclude "parts 空 白/*.conf"\nHost * !skip bad? [abc]\n', encoding="utf-8")
        (sub / "a.conf").write_text('Host laptop desk\nInclude config\n', encoding="utf-8")
        (sub / "b.conf").write_text('Host vm\n', encoding="utf-8")
        result = self.inventory()
        self.assertEqual(result["aliases"], ["desk", "local", "laptop", "vm"])
        self.assertTrue(result["warnings"])

    def test_match_exec_is_not_executed_and_conditionals_are_marked(self):
        self.path.write_text('Match exec "touch sentinel"\nInclude maybe.conf\nHost plain\n', encoding="utf-8")
        (self.root / "maybe.conf").write_text('Host conditional\n', encoding="utf-8")
        result = self.inventory()
        self.assertEqual(result["aliases"], ["conditional", "plain"])
        self.assertTrue(result["warnings"])
        self.assertFalse((self.root / "sentinel").exists())

    def test_tilde_absolute_and_equals_syntax_match_the_user_config_root(self):
        (self.root / "a.conf").write_text('hOsT = desk\nHost= local\nHost =quoted\n', encoding="utf-8")
        self.path.write_text('Include = ~/.ssh/a.conf\nInclude="' + (self.root / "a.conf").as_posix() + '"\n', encoding="utf-8")
        with patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)}):
            self.assertEqual(self.inventory()["aliases"], ["desk", "local", "quoted"])

    def test_unknown_expansions_are_reported_without_running_anything(self):
        self.path.write_text('Include %h.conf ${HOME}/unknown\nHost plain\n', encoding="utf-8")
        result = self.inventory()
        self.assertEqual(result["aliases"], ["plain"])
        self.assertTrue(result["warnings"])

    def test_no_config_is_an_empty_directory_not_a_guessed_local_alias(self):
        self.assertEqual(self.inventory(), {"aliases": [], "warnings": []})


class DeviceCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="device-cli-空 白-")
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.config = self.home / "services.yaml"
        self.config.write_text((ROOT / "skills/remote-access/services.example.yaml").read_text(encoding="utf-8"), encoding="utf-8")
        self.env = {**os.environ, "HOME": str(self.home), "USERPROFILE": str(self.home),
                    "XDG_CONFIG_HOME": str(self.home / ".config"), "REMOTE_ACCESS_SERVICES": str(self.config),
                    "PYTHONUTF8": "1"}

    def cli(self, entry, *args):
        return subprocess.run([sys.executable, str(entry), *args], env=self.env, cwd=str(self.home),
                              capture_output=True, text=True, encoding="utf-8", timeout=15)

    def test_config_output_is_utf8_without_parent_utf8_flags(self):
        self.env.update(PYTHONIOENCODING="cp1252", PYTHONUTF8="0")
        for entry in (ENTRY, SCRIPTS / "remote-access"):
            with self.subTest(entry=entry.name):
                result = self.cli(entry, "config", "check")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("個服務", result.stdout)

    def test_config_check_is_shared_without_rewriting(self):
        before = self.config.read_bytes()
        for entry in (ENTRY, SCRIPTS / "remote-access"):
            result = self.cli(entry, "config", "check", "--file", str(self.config))
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.config.read_bytes(), before)

    def test_passive_devices_never_evaluates_match_exec_or_claims_mapping(self):
        ssh = self.home / ".ssh"
        ssh.mkdir()
        sentinel = self.home / "should-not-exist"
        (ssh / "config").write_text(f'Host local desk\nMatch exec "touch {sentinel}"\n', encoding="utf-8")
        result = self.cli(ENTRY, "devices")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["ssh"]["aliases"], ["local", "desk"])
        self.assertTrue(data["ssh"]["warnings"])
        self.assertIn("未建立", data["mapping"])
        self.assertEqual(data["connections"], [])
        self.assertFalse(sentinel.exists())

    def test_tunnels_stay_in_remote_access_and_cua_local_is_not_claimed(self):
        result = self.cli(ENTRY, "funnel", "--help")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("remote-access", result.stderr)
        result = self.cli(SCRIPTS / "remote-access", "funnel", "--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.cli(ENTRY, "call", "cua", "--local", "list_windows")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.home / ".remote-access-cua").exists())


if __name__ == "__main__":
    unittest.main()

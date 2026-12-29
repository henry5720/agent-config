"""SSH 名錄只讀 Include，不執行條件指令；device-access 的 config check 跟 remote-access 共用。"""
import importlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills/remote-access/scripts"
ENTRY = ROOT / "skills/device-access/scripts/device-access"
sys.path.insert(0, str(SCRIPTS))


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


if __name__ == "__main__":
    unittest.main()

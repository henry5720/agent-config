"""device-access、remote-access 的每個子指令印 Deprecated 和新指令；exit code 不變；已刪的入口不在。"""
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REMOTE = ROOT / "skills/remote-access/scripts/remote-access"
DEVICE = ROOT / "skills/device-access/scripts/device-access"

NEW = {
    "config": "windows-mcp-hosts config",
    "up": "windows-mcp-hosts up",
    "down": "windows-mcp-hosts down",
    "ps": "windows-mcp-hosts ps",
    "key": "windows-mcp-hosts key",
    "funnel": "tailscale funnel",
    "quick-tunnel": "cloudflared tunnel",
}
REMOTE_SUBS = list(NEW)
DEVICE_SUBS = ["config", "up", "down", "ps"]


def run(entry, *args):
    return subprocess.run([sys.executable, str(entry), *args], capture_output=True, text=True, timeout=30)


class DeprecatedTest(unittest.TestCase):
    def test_every_subcommand_prints_deprecated_and_the_new_command(self):
        for entry, subs in ((REMOTE, REMOTE_SUBS), (DEVICE, DEVICE_SUBS)):
            for sub in subs:
                with self.subTest(entry=entry.name, sub=sub):
                    result = run(entry, sub, "--help")
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("Deprecated", result.stderr)
                    self.assertIn(NEW[sub], result.stderr)

    def test_exit_code_is_unchanged(self):
        # 子指令自己的錯誤碼照舊：config check 指到不存在的檔
        for entry in (REMOTE, DEVICE):
            with self.subTest(entry=entry.name):
                result = run(entry, "config", "check", "--file", "/nonexistent/services.yaml")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Deprecated", result.stderr)

    def test_removed_entries_are_gone(self):
        for entry, subs in ((REMOTE, ["mcp", "call"]), (DEVICE, ["devices", "mcp", "call"])):
            for sub in subs:
                with self.subTest(entry=entry.name, sub=sub):
                    self.assertNotEqual(run(entry, sub, "--help").returncode, 0)

    def test_cua_service_is_not_handled(self):
        for entry in (REMOTE, DEVICE):
            result = run(entry, "up", "cua", "--local")
            self.assertNotEqual(result.returncode, 0)
        self.assertFalse(list((ROOT / "skills/remote-access/scripts").glob("remote_access_cua*")))
        self.assertFalse((ROOT / "skills/remote-access/scripts/remote_access_mcp.py").exists())


if __name__ == "__main__":
    unittest.main()

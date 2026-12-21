"""browser-sop：轉 port 用 dotfiles 的 mise 任務 forward（#517），不再叫 remote-access 指令。"""
import re
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / "skills" / "browser-sop" / "SKILL.md"


class BrowserSopForwardTest(unittest.TestCase):
    def setUp(self):
        self.text = SKILL.read_text(encoding="utf-8")

    def test_uses_the_mise_forward_task(self):
        self.assertIn("mise -C $HOME run forward", self.text)

    def test_no_remote_access_skill_or_cli_left(self):
        # dotfiles 說明文件的路徑 docs/how-to/remote-access/ 是檔案位置,不算
        text = self.text.replace("docs/how-to/remote-access/", "")
        self.assertNotIn("remote-access", text)


if __name__ == "__main__":
    unittest.main()

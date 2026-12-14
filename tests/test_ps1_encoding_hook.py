"""hooks/ps1-encoding.yaml：寫完 .ps1 查有沒有「有中文但沒有 BOM」。

拿 yaml 裡 Claude Code、Codex 的 command 用 sh -c 跑，pi、OpenCode 的程式用 node 跑，HOME 換成暫存目錄、把 script 連進去；不連就是沒裝的機器。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "hooks" / "scripts" / "check-ps1-encoding.py"
BINDINGS = yaml.safe_load((ROOT / "hooks" / "ps1-encoding.yaml").read_text(encoding="utf-8"))["bindings"]


def node_with_types():
    node = shutil.which("node")
    ok = node and subprocess.run([node, "-p", "process.features.typescript"], capture_output=True, text=True).stdout.strip()
    return node if ok in ("strip", "transform") else None


NODE = node_with_types()
CHINESE = "Write-Host '中文'\n".encode()


class Ps1EncodingHook(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        link = self.home / ".config/skillshare/hooks/scripts/check-ps1-encoding.py"
        link.parent.mkdir(parents=True)
        link.symlink_to(SCRIPT)
        self.link = link

    def write(self, name, data, age=0):
        path = self.home / name
        path.write_bytes(data)
        os.utime(path, (time.time() - age,) * 2)
        return path

    def hook(self, tool_input, agent="claude"):
        command = BINDINGS[agent]["events"]["PostToolUse"][0]["hooks"][0]["command"]
        return subprocess.run(["sh", "-c", command], input=json.dumps({"cwd": str(self.home), "tool_input": tool_input}),
                              capture_output=True, text=True, timeout=10,
                              env={"HOME": str(self.home), "PATH": "/usr/bin:/bin", "PYTHONUTF8": "1"})

    def test_reports_every_way_of_writing(self):
        path = self.write("a.ps1", CHINESE)
        for agent, tool_input in (
            ("claude", {"file_path": str(path), "content": "x"}),
            ("claude", {"command": "cat > a.ps1 <<'EOF'\nWrite-Host 1\nEOF"}),
            ("codex", {"command": "*** Begin Patch\n*** Update File: a.ps1\n@@\n*** End Patch"}),
            ("codex", {"command": ["bash", "-lc", "printf x > ./a.ps1"]}),
        ):
            with self.subTest(agent=agent, tool_input=tool_input):
                proc = self.hook(tool_input, agent)
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertIn("a.ps1", proc.stderr)
                self.assertIn("BOM", proc.stderr)

    def test_file_path_with_space(self):
        path = str(self.write("my script.ps1", CHINESE))
        for key in ("file_path", "path"):  # Claude Code；pi、OpenCode
            with self.subTest(key=key):
                self.assertEqual(self.hook({key: path}).returncode, 2)

    def test_all_four_agents_are_bound(self):
        self.assertEqual(set(BINDINGS), {"claude", "codex", "pi", "opencode"})

    def node(self, code, driver):
        """把 binding 的程式當模組載入，driver 呼叫它並印 JSON。"""
        (self.home / "hook.ts").write_text(code, encoding="utf-8")
        (self.home / "run.mjs").write_text('import hook from "./hook.ts";\n' + driver, encoding="utf-8")
        proc = subprocess.run([NODE, str(self.home / "run.mjs")], capture_output=True, text=True, encoding="utf-8",
                              timeout=30, env={**os.environ, "HOME": str(self.home)})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    @unittest.skipUnless(NODE, "要能直接跑 TypeScript 的 node")
    def test_pi_appends_and_keeps_structured_content(self):
        self.write("a.ps1", CHINESE)
        self.write("ok.ps1", b"1")
        hit, quiet = self.node(BINDINGS["pi"]["code"], """
let on; hook({ on: (_name, fn) => { on = fn; } });
const call = (command) => on({ toolName: "bash", input: { command }, content: [{ type: "text", text: "out" }],
  structuredContent: { exit_code: 3 } }, { cwd: import.meta.dirname });
console.log(JSON.stringify([await call("x > a.ps1"), await call("x > ok.ps1") ?? null]));
""")
        self.assertEqual(hit["content"][0]["text"], "out")
        self.assertIn("BOM", hit["content"][1]["text"])
        self.assertEqual(hit["structuredContent"], {"exit_code": 3})
        self.assertIsNone(quiet)

    @unittest.skipUnless(NODE, "要能直接跑 TypeScript 的 node")
    def test_opencode_appends_and_uses_workdir(self):
        (self.home / "sub").mkdir()
        self.write("sub/a.ps1", CHINESE)
        stub = self.home / "node_modules/@opencode/plugin"
        stub.mkdir(parents=True)
        (stub / "package.json").write_text('{"type": "module", "exports": "./index.js"}')
        (stub / "index.js").write_text("export const Plugin = { define: (p) => p };")
        results = self.node(BINDINGS["opencode"]["package"]["index.ts"], """
let after; await hook.setup({ location: { directory: import.meta.dirname, project: {} },
  tool: { hook: (_name, fn) => { after = fn; } } });
const call = (content, extra) => { const e = { tool: "shell", status: "completed",
  input: { command: "x > a.ps1", workdir: "sub" }, result: { content, metadata: 1 }, ...extra }; after(e); return e.result; };
console.log(JSON.stringify([call("out"), call([{ type: "text", text: "out" }]), call("out", { status: "error" }), call(undefined)]));
""")
        self.assertIn("BOM", results[0]["content"])
        self.assertIn("BOM", results[1]["content"][1]["text"])
        self.assertEqual([r["metadata"] for r in results], [1, 1, 1, 1])
        self.assertEqual((results[2]["content"], results[3].get("content")), ("out", None))

    def test_long_token_is_fast(self):
        self.write("a.ps1", CHINESE)
        for long in ("a" * 500_000, ".ps1." * 100_000):
            start = time.monotonic()
            self.assertEqual(self.hook({"command": f"echo {long} > a.ps1"}).returncode, 2)
            self.assertLess(time.monotonic() - start, 5)

    def test_odd_name_does_not_hide_other_files(self):
        self.write("a.ps1", CHINESE)
        self.assertEqual(self.hook({"command": f"cat ~nosuch/b.ps1 {'x' * 300}.ps1 a.ps1"}).returncode, 2)

    def test_suggested_repair_works_on_quoted_name(self):
        path = self.write("it's.ps1", CHINESE)
        message = self.hook({"file_path": str(path)}).stderr
        subprocess.run(["sh", "-c", message.split("補 BOM：")[1].split("；")[0]], check=True)
        self.assertEqual(path.read_bytes(), b"\xef\xbb\xbf" + CHINESE)

    def test_big5_is_not_told_to_prepend_bom(self):
        message = self.hook({"file_path": str(self.write("b.ps1", "'中文'".encode("big5")))}).stderr
        self.assertIn("不是 UTF-8", message)
        self.assertNotIn("sed", message)

    def test_quiet_when_fine(self):
        for name, data, age in (
            ("ascii.ps1", b"Write-Host 1\n", 0),
            ("bom.ps1", b"\xef\xbb\xbf" + CHINESE, 0),
            ("seven.ps1", b"#Requires -Version 7.0\n" + CHINESE, 0),
            ("shebang.ps1", b"#!/usr/bin/env pwsh\n" + CHINESE, 0),
            ("old.ps1", CHINESE, 3600),  # 只是讀或執行舊檔
            ("tmpl.ps1.tmpl", CHINESE, 0),  # chezmoi 樣板，渲染後才是腳本
            ("a.py", CHINESE, 0),
        ):
            with self.subTest(name=name):
                self.write(name, data, age)
                self.write("tmpl.ps1", CHINESE)  # 樣板檔名不能被截成這支
                proc = self.hook({"command": f"cat {name}", "file_path": name})
                self.assertEqual((proc.returncode, proc.stderr), (0, ""))

    def test_quiet_on_other_payloads_and_missing_script(self):
        for tool_input in ({"command": "ls; echo missing.ps1"}, None, "text", {"n": 1}):
            self.assertEqual(self.hook(tool_input).returncode, 0)
        for raw in ("", "not json", "[1]"):
            self.assertEqual(subprocess.run([sys.executable, str(SCRIPT), "--hook"], input=raw, text=True).returncode, 0)
        self.write("a.ps1", CHINESE)
        self.link.unlink()
        self.assertEqual(self.hook({"file_path": "a.ps1"}).returncode, 0)

    def test_this_repo_passes(self):
        files = subprocess.run(["git", "ls-files", "*.ps1"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
        self.assertTrue(files)
        subprocess.run([sys.executable, str(SCRIPT), *files], cwd=ROOT, check=True)

    def test_cli_for_ci(self):
        good, wrong = self.write("g.ps1", b"1\n"), self.write("w.ps1", CHINESE, age=3600)
        run = lambda *a: subprocess.run([sys.executable, str(SCRIPT), *map(str, a)], capture_output=True, text=True,
                                        env={**os.environ, "PYTHONUTF8": "1"}).returncode
        self.assertEqual((run(good), run(good, wrong)), (0, 1))


if __name__ == "__main__":
    unittest.main()

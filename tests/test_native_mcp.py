"""原生 Windows gateway：配置與協定 fixture，不啟動真桌面服務。"""
import copy
import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import venv

import anyio
from mcp import Client, StdioServerParameters
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "remote-access" / "scripts"
sys.path.insert(0, str(SCRIPTS))
config = importlib.import_module("remote_access_config")
gateway = importlib.import_module("remote_access_mcp")


class NativeConfigTest(unittest.TestCase):
    def setUp(self):
        state = tempfile.TemporaryDirectory(prefix="native-config-state-")
        self.addCleanup(state.cleanup)
        patcher = patch.object(gateway.ras, "state_dir", return_value=Path(state.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.svc = yaml.safe_load((ROOT / "skills/remote-access/services.example.yaml").read_text(encoding="utf-8"))["services"]["windows-mcp"]
        self.native = {"command": r"%LOCALAPPDATA%\mise\shims\windows-mcp.exe",
                       "args": ["serve", "--transport", "stdio"]}

    def test_cli_config_output_is_utf8_even_when_parent_uses_cp1252(self):
        with tempfile.TemporaryDirectory(prefix="native-cli-codec-") as directory:
            root = Path(directory)
            fixture = root / "services.yaml"
            fixture.write_text(yaml.safe_dump({"services": {"windows-mcp": self.svc}}), encoding="utf-8")
            env = {**os.environ, "HOME": directory, "USERPROFILE": directory,
                   "REMOTE_ACCESS_SERVICES": str(fixture), "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}
            result = subprocess.run([sys.executable, "-B", str(SCRIPTS / "remote-access"), "config", "check"],
                                    env=env, cwd=directory, capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
            self.assertIn("個服務", result.stdout.decode("utf-8"))

    def test_launcher_requirements_are_source_pins(self):
        pins = (SCRIPTS / "requirements-mcp.txt").read_text(encoding="utf-8").splitlines()
        self.assertEqual(pins, ["mcp==2.3.0", "PyYAML==6.0.2"])
        self.assertEqual(gateway.REQUIREMENTS, pins)

    def test_native_optional_config_is_accepted_without_rewriting_legacy(self):
        old = copy.deepcopy(self.svc)
        config.validate_service(old, "windows-mcp")
        self.svc["proxy"]["local_stdio_windows"] = self.native
        config.validate_service(self.svc, "windows-mcp")
        self.assertEqual(self.svc["proxy"]["local_stdio"], old["proxy"]["local_stdio"])

    def test_native_only_proxy_does_not_require_wsl_script(self):
        self.svc["proxy"] = {"local_stdio_windows": self.native}
        config.validate_service(self.svc, "windows-mcp")

    def test_invalid_native_commands_and_args_are_rejected(self):
        for change in ({"command": "windows-mcp.exe"}, {"command": r"%SECRET%\tool.exe"},
                       {"command": r"C:\tools\server.cmd"}, {"command": r"C:server.exe"},
                       {"args": "serve --transport stdio"}, {"args": ["serve", None]},
                       {"args": ["serve\x00"]}, {"extra": True}):
            with self.subTest(change=change):
                svc = copy.deepcopy(self.svc)
                svc["proxy"]["local_stdio_windows"] = {**self.native, **change}
                with self.assertRaises(config.ConfigError):
                    config.validate_service(svc, "windows-mcp")

    def test_explicit_local_never_discovers_remote_or_requires_alias(self):
        self.svc["proxy"]["local_stdio_windows"] = self.native
        with patch.object(gateway.sys, "platform", "win32"), \
                patch.dict(os.environ, {"LOCALAPPDATA": r"C:\空 白\Local"}), \
                patch.object(Path, "is_file", return_value=True), \
                patch.object(gateway.ras, "ssh_hosts", side_effect=AssertionError("不可查 SSH")), \
                patch.object(gateway.Proxy, "guarded", side_effect=AssertionError("不可探測別台")):
            target = gateway.Proxy("windows-mcp", self.svc).pick(None, local=True)
        self.assertEqual(target["mode"], "local")
        self.assertEqual(target["stdio"], {"command": r"C:\空 白\Local\mise\shims\windows-mcp.exe",
                                          "args": ["serve", "--transport", "stdio"]})

    def test_missing_native_permission_or_file_never_falls_back(self):
        for configured, exists in ((False, True), (True, False)):
            with self.subTest(configured=configured, exists=exists):
                svc = copy.deepcopy(self.svc)
                if configured:
                    svc["proxy"]["local_stdio_windows"] = self.native
                with patch.object(gateway.sys, "platform", "win32"), \
                        patch.dict(os.environ, {"LOCALAPPDATA": r"C:\fixture"}), \
                        patch.object(Path, "is_file", return_value=exists), \
                        patch.object(gateway.Proxy, "guarded", side_effect=AssertionError("不可 fallback")):
                    with self.assertRaises(gateway.ToolError):
                        gateway.Proxy("windows-mcp", svc).pick(None, local=True)

    def test_legacy_default_and_explicit_alias_local_keep_their_meaning(self):
        target = {"host": "local", "mode": "ssh-forward"}
        with patch.object(gateway.Proxy, "guarded", return_value=({"local": target}, {})):
            proxy = gateway.Proxy("windows-mcp", self.svc)
            self.assertEqual(proxy.pick(None), target)
            self.assertEqual(proxy.pick("local"), target)

    def test_native_environment_errors_are_not_silently_expanded(self):
        with self.assertRaises(config.ConfigError):
            config.native_stdio_config(self.native, environ={})
        for command in (r"%LOCALAPPDATA\tool.exe", r"C:\tools\%\tool.exe", r"C:\tools\$HOME\tool.exe"):
            with self.subTest(command=command), self.assertRaises(config.ConfigError):
                config.native_stdio_config({**self.native, "command": command})

    def test_host_and_local_are_exclusive_before_any_discovery(self):
        with patch.object(gateway.Proxy, "guarded", side_effect=AssertionError("不可連線")):
            for local in (True, False, "true", None):
                with self.subTest(local=local), self.assertRaises(gateway.ToolError):
                    gateway.Proxy("windows-mcp", self.svc).pick("local", local=local)


class StdioProtocolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="native-mcp-空 白-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.scripts = self.root / "source 空 白" / "scripts"
        shutil.copytree(SCRIPTS, self.scripts)
        self.backend = self.root / "service 空 白.py"
        shutil.copyfile(ROOT / "tests/fixtures/native_mcp_server.py", self.backend)
        runtime = self.root / "runtime 空 白"
        venv.EnvBuilder(with_pip=False).create(runtime)
        self.exe = runtime / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        self.log = self.root / "calls.jsonl"
        home = self.root / "isolated-home"
        home.mkdir()
        self.env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home),
                    "XDG_CONFIG_HOME": str(home / ".config"), "XDG_STATE_HOME": str(home / ".state"),
                    "REMOTE_ACCESS_MCP_REEXEC": "1", "PYTHONUTF8": "1", "NATIVE_MCP_LOG": str(self.log),
                    "NATIVE_FIXTURE_EXE": str(self.exe), "NATIVE_FIXTURE_SCRIPT": str(self.backend)}
        self.env.pop("WSL_INTEROP", None)
        self.env.pop("WINDOWS_MCP_AUTH_KEY", None)
        data = yaml.safe_load((ROOT / "skills/remote-access/services.example.yaml").read_text(encoding="utf-8"))
        if os.name == "nt":
            data["services"]["windows-mcp"]["proxy"] = {"local_stdio_windows": {
                "command": str(self.exe), "args": [str(self.backend), "serve", "--transport", "stdio"]}}
        path = self.root / "services.yaml"
        path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
        self.env["REMOTE_ACCESS_SERVICES"] = str(path)
        self.entry = self.scripts / "remote-access"
        self.args = [str(self.entry), "mcp", "windows-mcp"]
        if os.name != "nt":
            # POSIX 跑相同 gateway 協定／argv seam；真 Windows 在 CI 直接跑未替換的 CLI 與 native adapter。
            harness = self.scripts / "protocol-fixture.py"
            harness.write_text('import os, anyio\nimport remote_access_mcp as m\n'
                               'class Fixture(m.Proxy):\n'
                               ' def local_target(self):\n'
                               '  return {"host":"fixture-local","mode":"local","stdio":'
                               '{"command":os.environ["NATIVE_FIXTURE_EXE"],"args":'
                               '[os.environ["NATIVE_FIXTURE_SCRIPT"],"serve","--transport","stdio"]}}\n'
                               ' def discover_all(self, local):\n'
                               '  return {"fixture-local":self.local_target()}, {}\n'
                               'anyio.run(m.serve, Fixture("windows-mcp",m.ras.load_services()["windows-mcp"]))\n',
                               encoding="utf-8")
            self.args = [str(harness)]
        self.cwd = self.root / "unrelated cwd"
        self.cwd.mkdir()

    def run_client(self, fn):
        async def run():
            with anyio.fail_after(30):
                async with Client(StdioServerParameters(command=sys.executable, args=["-B", *self.args],
                                                        env=self.env, cwd=str(self.cwd)),
                                  mode="legacy", cache=None) as c:
                    return await fn(c)
        return anyio.run(run)

    def test_stdio_argv_and_gateway_do_not_leak_local_flag(self):
        async def run(c):
            tools = {t.name: t for t in (await c.list_tools()).tools}
            result = await c.call_tool("echo", {"local": True, "value": "空 白 & quoted"})
            again = await c.call_tool("echo", {"local": True, "value": "again"})
            return tools, result, again
        tools, result, again = self.run_client(run)
        self.assertIn("host", tools["echo"].input_schema["properties"])
        self.assertIn("local", tools["echo"].input_schema["properties"])
        self.assertEqual(tools["echo"].input_schema["required"], ["value"])
        self.assertFalse(result.is_error)
        self.assertEqual(json_text(result), {"value": "空 白 & quoted"})
        self.assertEqual(json_text(again), {"value": "again"})
        rows = [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([r["argv"] for r in rows if "argv" in r], [["serve", "--transport", "stdio"]])
        self.assertEqual([r["call"] for r in rows if "call" in r], [{"value": "空 白 & quoted"}, {"value": "again"}])
        self.assertTrue(any("exit" in r for r in rows), "backend 未收到 stdio 關閉")

    def test_explicit_host_local_is_not_routed_to_native_local(self):
        async def run(c):
            await c.list_tools()
            return await c.call_tool("echo", {"host": "local", "value": "must not run"})
        result = self.run_client(run)
        self.assertTrue(result.is_error)
        self.assertNotIn('"call"', self.log.read_text(encoding="utf-8"))

    def test_schema_collision_is_reported_not_overwritten(self):
        from mcp.shared.exceptions import MCPError
        async def run(c):
            with self.assertRaises(MCPError):
                await c.list_tools()
        for field in ("local", "host"):
            with self.subTest(field=field):
                self.env["NATIVE_MCP_COLLISION"] = field
                self.run_client(run)
        self.assertNotIn('"call"', self.log.read_text(encoding="utf-8"))


def json_text(result):
    return json.loads("".join(c.text for c in result.content if hasattr(c, "text")))


if __name__ == "__main__":
    unittest.main()

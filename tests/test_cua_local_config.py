"""CUA 本機許可只讀同一份 services.yaml；不啟動 Driver 或操作桌面。"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills/remote-access/scripts"
DEVICE = ROOT / "skills/device-access/scripts/device-access"
REMOTE = SCRIPTS / "remote-access"
sys.path.insert(0, str(SCRIPTS))


class LocalCuaConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = self.root / "services.yaml"
        self.data = {"services": {"cua": {"mode": "herdr"}}}
        self.env = {**os.environ, "HOME": str(self.root), "USERPROFILE": str(self.root),
                    "REMOTE_ACCESS_SERVICES": str(self.config), "PYTHONUTF8": "1"}
        self.env.pop("WSL_INTEROP", None)
        self.write()

    def write(self):
        self.config.write_text(yaml.safe_dump(self.data), encoding="utf-8")

    def cli(self, entry, *args):
        return subprocess.run([sys.executable, str(entry), *args], env=self.env, cwd=self.root,
                              capture_output=True, text=True, encoding="utf-8", timeout=15)

    def test_same_config_check_accepts_cua_local_bool_in_both_entries(self):
        for enabled in (True, False):
            self.data["services"]["cua"]["local_windows"] = enabled
            self.write()
            for entry in (DEVICE, REMOTE):
                with self.subTest(enabled=enabled, entry=entry.name):
                    result = self.cli(entry, "config", "check")
                    self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / ".local").exists())

    def test_local_permission_is_neither_host_override_nor_other_service(self):
        cases = [
            {"cua": {"mode": "herdr", "local_windows": "true"}},
            {"cua": {"mode": "herdr", "hosts": {"local": {"local_windows": True}}}},
            {"other": {"mode": "herdr", "local_windows": True}},
        ]
        for services in cases:
            with self.subTest(services=services):
                self.data = {"services": services}
                self.write()
                result = self.cli(DEVICE, "config", "check")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("local_windows", result.stderr)

    def test_local_commands_share_opt_in_before_transport_and_create_no_state(self):
        for enabled in (None, False):
            if enabled is not None:
                self.data["services"]["cua"]["local_windows"] = enabled
                self.write()
            for entry in (DEVICE, REMOTE):
                for action in ("up", "ps", "down", "call"):
                    args = [action, "cua", "--local"]
                    if action == "call":
                        args += ["health_report", "{}"]
                    with self.subTest(enabled=enabled, entry=entry.name, action=action):
                        result = self.cli(entry, *args)
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn("local_windows", result.stderr)
                        self.assertFalse((self.root / ".local").exists())

    def test_opt_in_is_not_transport_readiness_or_permission_to_fallback(self):
        self.data["services"]["cua"]["local_windows"] = True
        self.write()
        for entry in (DEVICE, REMOTE):
            if sys.platform == "win32":
                # 允許後也不在CI嘗試真的up；以確定拒絕的OS gate驗兩入口。
                import remote_access_cua_local as local
                from remote_access_cua_windows import Refused
                loader = importlib.machinery.SourceFileLoader("gate_entry", str(entry))
                spec = importlib.util.spec_from_loader(loader.name, loader)
                module = importlib.util.module_from_spec(spec); loader.exec_module(module)
                with patch.dict(os.environ, self.env), patch.object(local, "NativeWindows", side_effect=Refused("fixture session gate")), \
                        contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                    module.main(["up", "cua", "--local"])
                self.assertEqual(error.exception.code, 1)
            else:
                result = self.cli(entry, "up", "cua", "--local")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("原生 Windows", result.stderr)
            self.assertFalse((self.root / ".local").exists())

    def test_mcp_permission_cannot_authorize_cua_or_vice_versa(self):
        example = yaml.safe_load((SCRIPTS.parent / "services.example.yaml").read_text(encoding="utf-8"))
        mcp = example["services"]["windows-mcp"]
        mcp["proxy"]["local_stdio_windows"] = {"command": r"C:\fixture\windows-mcp.exe", "args": ["serve"]}
        self.data = {"services": {"windows-mcp": mcp}}
        self.write()
        for entry in (DEVICE, REMOTE):
            result = self.cli(entry, "up", "cua", "--local")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("local_windows", result.stderr)
            result = self.cli(entry, "up", "windows-mcp", "--local")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("local_windows", result.stderr)
        self.data = {"services": {"cua": {"mode": "herdr", "local_windows": True}}}
        self.write()
        result = self.cli(DEVICE, "mcp", "cua")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("proxy", result.stderr)

    def test_missing_target_and_bad_local_json_stop_before_config(self):
        self.config.unlink()
        for entry in (DEVICE, REMOTE):
            for args in (("up", "cua"), ("down", "cua"), ("call", "cua", "health_report"),
                         ("call", "cua", "--local"), ("call", "cua", "--local", "click", "[]")):
                with self.subTest(entry=entry.name, args=args):
                    result = self.cli(entry, *args)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertNotIn("找不到服務配置", result.stderr)
                    self.assertFalse((self.root / ".local").exists())

    def test_mixed_host_selector_is_rejected_before_even_reading_config(self):
        self.config.unlink()
        for entry in (DEVICE, REMOTE):
            for args in (("up", "cua", "local", "--local"),
                         ("call", "cua", "local", "--local", "health_report", "{}"),
                         ("call", "cua", "--local", "local", "health_report", "{}")):
                with self.subTest(entry=entry.name, args=args):
                    result = self.cli(entry, *args)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertNotIn("找不到服務配置", result.stderr)
                    self.assertFalse((self.root / ".local").exists())

    def test_absent_config_is_not_replaced_by_public_example(self):
        self.config.unlink()
        for action in ("up", "ps", "call", "down"):
            args = [action, "cua", "--local"] + (["health_report"] if action == "call" else [])
            result = self.cli(DEVICE, *args)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("找不到服務配置", result.stderr)
            self.assertFalse(self.config.exists())

    def test_devices_without_config_fails_without_fallback(self):
        self.config.unlink()
        result = self.cli(DEVICE, "devices")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("找不到服務配置", result.stderr)
        self.assertFalse((self.root / ".local").exists())

    def test_devices_is_offline_and_uses_only_this_service_permission(self):
        loader = importlib.machinery.SourceFileLoader("cua_device_entry", str(DEVICE))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        entry = importlib.util.module_from_spec(spec)
        loader.exec_module(entry)
        for enabled in (False, True):
            self.data["services"]["cua"]["local_windows"] = enabled
            self.write()
            output = io.StringIO()
            with patch.dict(os.environ, self.env), patch.object(sys, "platform", "win32"), \
                    patch("subprocess.run", side_effect=AssertionError("離線名錄不可執行任何程序")), \
                    contextlib.redirect_stdout(output):
                entry.devices([])
            local = json.loads(output.getvalue())["local"]["services"]
            self.assertEqual([row["service"] for row in local], ["cua"] if enabled else [])
            if enabled:
                self.assertEqual(local[0]["state"], "configured-not-probed")
                self.assertEqual(local[0]["transport_status"], "official-cli-not-probed")


class LocalSelectorAbbreviationTest(unittest.TestCase):
    def invoke(self, entry_path, args):
        import remote_access_cua as cua
        import remote_access_service as service

        loader = importlib.machinery.SourceFileLoader("selector_entry", str(entry_path))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        entry = importlib.util.module_from_spec(spec)
        loader.exec_module(entry)
        effects = []

        class Output(io.StringIO):
            buffer = io.BytesIO()

            def reconfigure(self, **kwargs):
                pass

        def handler(name):
            return lambda value: effects.append((name, value))

        def resolve(value):
            effects.append(("resolve", value))
            return {"mode": "herdr"}

        code = 0
        with patch.object(service, "cmd_up", side_effect=handler("up")), \
                patch.object(service, "cmd_down", side_effect=handler("down")), \
                patch.object(service, "cmd_ps", side_effect=handler("ps")), \
                patch.object(cua, "resolve", side_effect=resolve), \
                patch.object(cua, "recorded", return_value=[("cua", "box")]), \
                patch.object(cua, "call", side_effect=lambda *args: (effects.append(("call", args)) or ("", b"{}", b""))), \
                patch("subprocess.run", side_effect=AssertionError("選機驗證前不可執行任何程序")), \
                contextlib.redirect_stdout(Output()), contextlib.redirect_stderr(io.StringIO()):
            try:
                entry.main(args)
            except SystemExit as error:
                code = error.code
        return code, effects

    def test_abbreviated_local_selectors_never_reach_any_handler(self):
        for entry in (DEVICE, REMOTE):
            for action in ("up", "ps", "call", "down"):
                for selector in ("--l", "--lo", "--loc", "--loca", "--l=true", "--loc=true", "--local-p=18001"):
                    args = [action, "cua", "box"]
                    if action == "call":
                        args += ["health_report", "{}"]
                    args += [selector]
                    with self.subTest(entry=entry.name, args=args):
                        code, effects = self.invoke(entry, args)
                        self.assertEqual(effects, [], "目標衝突仍抵達操作 handler")
                        self.assertEqual(code, 2)

    def test_full_local_port_and_literal_local_alias_remain_remote(self):
        for entry in (DEVICE, REMOTE):
            with self.subTest(entry=entry.name):
                code, effects = self.invoke(entry, ["up", "windows-mcp", "box", "--local-port", "18001"])
                self.assertEqual(code, 0)
                self.assertEqual(effects[0][0], "up")
                self.assertEqual(effects[0][1].host, "box")
                self.assertEqual(effects[0][1].local_port, 18001)
                code, effects = self.invoke(entry, ["up", "windows-mcp", "box", "--create", "--dry"])
                self.assertEqual(code, 0)
                self.assertTrue(effects[0][1].create_task)
                self.assertTrue(effects[0][1].dry_run)
                code, effects = self.invoke(entry, ["down", "cua", "local"])
                self.assertEqual(code, 0)
                self.assertEqual(effects[0][0], "down")
                self.assertEqual(effects[0][1].host, "local")


if __name__ == "__main__":
    unittest.main()

"""device-access 的真 stdio 協定；Windows 直接跑新入口，POSIX 沿用可控 transport harness。"""
import json
import os
import shutil
import unittest
from pathlib import Path

import jsonschema
import test_native_mcp as native

ENTRY = native.ROOT / "skills/device-access/scripts/device-access"


class DeviceProtocolTest(native.StdioProtocolTest):
    def setUp(self):
        super().setUp()
        shared = self.root / "source 空 白" / "skills" / "remote-access" / "scripts"
        shared.parent.mkdir(parents=True)
        self.scripts.rename(shared)
        self.scripts = shared
        entry = shared.parents[1] / "device-access/scripts/device-access"
        self.assertEqual(entry.parents[2] / "remote-access/scripts", shared)
        entry.parent.mkdir(parents=True)
        shutil.copyfile(ENTRY, entry)
        if os.name == "nt":
            self.args = [str(entry), "mcp", "windows-mcp"]
        else:
            harness = shared / "protocol-fixture.py"
            text = harness.read_text(encoding="utf-8")
            text = text.replace('m.ras.load_services()["windows-mcp"]))',
                                'm.ras.load_services()["windows-mcp"],strict=True))')
            harness.write_text(text, encoding="utf-8")
            self.args = [str(harness)]

    def test_missing_invalid_or_double_selection_never_executes(self):
        async def run(c):
            await c.list_tools()
            values = [{"value": "no target"}, {"value": "null", "local": None},
                      {"value": "false", "local": False}, {"value": "both", "host": "local", "local": True},
                      {"value": "empty host", "host": "", "local": True}]
            return [await c.call_tool("echo", value) for value in values]
        results = self.run_client(run)
        self.assertTrue(all(result.is_error for result in results))
        self.assertNotIn('"call"', self.log.read_text(encoding="utf-8"))

    def test_schema_requires_exactly_one_selection_without_erasing_required_args(self):
        async def run(c):
            return {t.name: t for t in (await c.list_tools()).tools}["echo"].input_schema
        schema = self.run_client(run)
        for value in ({"value": "ok", "local": True}, {"value": "ok", "host": "local"}):
            jsonschema.validate(value, schema)
        for value in ({"local": True}, {"value": "missing"},
                      {"value": "both", "host": "local", "local": True}):
            with self.subTest(value=value), self.assertRaises(jsonschema.ValidationError):
                jsonschema.validate(value, schema)


if __name__ == "__main__":
    unittest.main()

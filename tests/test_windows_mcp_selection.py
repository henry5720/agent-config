"""windows-mcp-hosts mcp 的選機規則（真 stdio 協定）：host、local:true 恰好給一個，不然在連線前就拒絕。"""
import unittest

import jsonschema
import test_windows_native_mcp as native


class DeviceProtocolTest(native.StdioProtocolTest):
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

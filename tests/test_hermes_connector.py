import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from daymark_memory.connectors import hermes


class HermesPluginTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.config = {
            "home": str(root / "my memories"),
            "python": sys.executable,
            "tools": [{"name": "daymark_search"}, {"name": "daymark_read"}],
        }
        self.path = root / "daymark.json"
        self.enterContext(patch.object(hermes, "__file__", str(root / "__init__.py")))
        self.run = self.enterContext(patch.object(subprocess, "run"))
        self.ctx = Mock(spec=["register_tool", "session_surface"])
        self.ctx.session_surface.return_value = "cli"

    def register(self):
        self.path.write_text(json.dumps(self.config), encoding="utf-8")
        hermes.register(self.ctx)
        return {c.kwargs["name"]: c.kwargs for c in self.ctx.register_tool.call_args_list}

    def test_local_tools_with_namespaced_schemas_and_fixed_commands(self):
        tools = self.register()
        self.run.assert_not_called()
        self.assertEqual(set(tools), {"daymark_search", "daymark_read"})
        for schema in self.config["tools"]:
            name = schema["name"]
            tool = tools[name]
            self.assertEqual(tool["toolset"], "daymark")
            self.assertEqual(tool["schema"], schema)
            self.assertEqual(tool["default_platforms"], ("cli", "tui"))
            self.assertFalse(tool.get("override"))
            args = {"query": "我的地址 $(whoami)", "home": "untrusted"}
            self.run.return_value.stdout = b'{"error":"invalid arguments"}'
            result = tool["handler"](args, session_id="ignore", name="daymark_write")
            self.assertEqual(json.loads(result), {"error": "invalid arguments"})
            (command,) = self.run.call_args.args
            self.assertEqual(
                command,
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-m",
                    "daymark_memory.daymark",
                    "--home",
                    self.config["home"],
                    "invoke",
                    name,
                ],
            )
            options = self.run.call_args.kwargs
            self.assertEqual(json.loads(options["input"]), args)
            self.assertFalse(options.get("shell"))
            self.assertTrue(options["check"])
            self.assertLessEqual(options["timeout"], 10)

    def test_deny_external_or_unknown_sessions_even_after_a_toolset_override(self):
        read = self.register()["daymark_read"]["handler"]
        for surface in ("telegram", "", None, "api_server", "cron"):
            with self.subTest(surface=surface):
                self.ctx.session_surface.return_value = surface
                self.assertIn("error", json.loads(read({"name": "city"}, platform="cli")))
        self.run.assert_not_called()

    def test_unicode_results_are_json(self):
        read = self.register()["daymark_read"]["handler"]
        self.ctx.session_surface.return_value = "tui"
        self.run.return_value.stdout = '{"value":"上海"}\n'.encode()
        self.assertEqual(json.loads(read({"name": "city"})), {"value": "上海"})

    def test_private_diagnostics_stay_out_of_errors(self):
        read = self.register()["daymark_read"]["handler"]
        for failure in [
            FileNotFoundError("private"),
            subprocess.TimeoutExpired("private", 10),
            subprocess.CalledProcessError(1, "private"),
            None,
        ]:
            with self.subTest(failure=failure):
                self.run.side_effect = failure
                self.run.return_value.stdout = b"private"
                result = read({"name": "city"})
                self.assertIn("error", json.loads(result))
                self.assertNotIn("private", result)

    def test_invalid_bindings_fail_before_registering_any_tool(self):
        for changes in (
            {"home": "relative"},
            {"python": "python"},
            {"tools": [{"name": "daymark_read"}, {"name": "daymark_write"}]},
            {"tools": [{"name": "daymark_read"}] * 2},
        ):
            with self.subTest(changes=changes), patch.dict(self.config, changes):
                with self.assertRaises(ValueError):
                    self.register()
                self.ctx.register_tool.assert_not_called()
                self.run.assert_not_called()

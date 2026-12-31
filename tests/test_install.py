"""Operator workflow for host activation. Use only temporary profiles and local CLIs."""

import io
import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from daymark_memory.connectors import deployment
from daymark_memory.daymark import main


class ActivationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "HERMES_HOME": str(self.root / "hermes"),
                    "OPENCLAW_STATE_DIR": str(self.root / "oc"),
                },
            )
        )
        self.home = self.root / "ledger"
        self.out = self.enterContext(patch("sys.stdout", io.StringIO()))
        self.err = self.enterContext(patch("sys.stderr", io.StringIO()))
        self.enterContext(patch.object(deployment, "probe"))
        self.which = self.enterContext(
            patch("shutil.which", side_effect=lambda name: "/bin/" + name)
        )
        self.plugin = {
            "id": deployment.ID,
            "enabled": True,
            "imported": True,
            "status": "loaded",
            "toolNames": ["daymark_search", "daymark_read"],
            "rootDir": str(self.root / "oc/extensions/daymark-ledger"),
        }

        def run(cmd, **kwargs):
            data = json.dumps({"plugin": self.plugin}) if "inspect" in cmd else ""
            return subprocess.CompletedProcess(cmd, 0, data)

        self.run = self.enterContext(patch("subprocess.run", side_effect=run))

    def command(self, *args):
        return main(["--home", str(self.home), *args])

    def test_activate_and_uninstall(self):
        self.assertEqual(self.command("install", "both"), 0)
        args = [c.args[0][1:] for c in self.run.call_args_list]
        self.assertEqual(
            args,
            [
                ["plugins", "enable", "daymark-ledger"],
                ["plugins", "doctor", "daymark-ledger", "--ci"],
                ["plugins", "enable", "daymark-ledger"],
                ["plugins", "inspect", "daymark-ledger", "--runtime", "--json"],
            ],
        )
        self.run.reset_mock()
        self.assertEqual(self.command("uninstall", "both"), 0)
        self.assertEqual([c.args[0][2] for c in self.run.call_args_list], ["disable", "disable"])
        self.assertTrue((self.home / "ledger.sqlite3").is_file())
        self.assertFalse((self.root / "hermes/plugins/daymark-ledger").exists())

    def test_absent_cli_preflight(self):
        self.which.side_effect = lambda host: None if host == "openclaw" else "/bin/hermes"
        self.assertNotEqual(self.command("install", "both"), 0)
        self.run.assert_not_called()
        self.assertFalse((self.root / "hermes").exists())

    def test_zero_exit_is_not_an_openclaw_health_check(self):
        for delta in [
            {"status": "error"},
            {"enabled": False},
            {"imported": False},
            {"toolNames": ["daymark_read"]},
            {"rootDir": str(self.root)},
        ]:
            with self.subTest(delta=delta), patch.dict(self.plugin, delta):
                self.assertNotEqual(self.command("install", "openclaw"), 0)
        self.assertNotIn("verified", self.out.getvalue().lower())

    def test_blocked_enable_and_disable_preserve_files(self):
        self.assertEqual(self.command("connect", "hermes"), 0)
        self.run.assert_not_called()
        self.run.side_effect = subprocess.CalledProcessError(1, ["hermes"])
        self.assertNotEqual(self.command("install", "hermes"), 0)
        self.assertNotEqual(self.command("uninstall", "hermes"), 0)
        self.assertTrue((self.root / "hermes/plugins/daymark-ledger/plugin.yaml").is_file())


INSTALLER = Path(__file__).resolve().parents[1] / "install.sh"


@unittest.skipUnless(os.name == "posix" and INSTALLER.is_file(), "requires a POSIX checkout")
class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())) / "personal profile"
        self.home.mkdir()
        self.runtime = self.home / ".daymark/runtime"
        self.stub(self.home / "hermes", "exit 1")

    def stub(self, path, body):
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o700)

    def install(self, host):
        return subprocess.run(
            ["/bin/sh", str(INSTALLER), host],
            env={"HOME": str(self.home), "PATH": str(self.home)},
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )

    def test_invalid_or_missing_host_never_creates_runtime(self):
        for target in ["other", "both", "openclaw"]:
            self.assertNotEqual(self.install(target).returncode, 0)
        self.assertFalse(self.runtime.exists())

    def test_foreign_runtime_refused_and_managed_runtime_reused(self):
        (self.runtime / "bin").mkdir(parents=True)
        self.stub(self.runtime / "bin/daymark", 'echo "$@"')
        self.assertNotEqual(self.install("hermes").returncode, 0)
        (self.runtime / ".daymark-managed").touch()
        repeated = self.install("hermes")
        self.assertEqual(repeated.returncode, 0)
        self.assertIn("install hermes", repeated.stdout)

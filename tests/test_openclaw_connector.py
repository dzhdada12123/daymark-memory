"""Exercise OpenClaw's v2 tool factories in Node without a running gateway."""

import json
import shutil
import subprocess
import tempfile
import unittest
import venv
from pathlib import Path

from daymark_memory.connectors.ledger import TOOLS

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "daymark_memory" / "connectors" / "openclaw"


@unittest.skipUnless(shutil.which("node"), "OpenClaw requires Node")
class OpenClawConnectorTests(unittest.TestCase):
    def test_local_tools_and_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "plugin"
            shutil.copytree(PLUGIN, target)
            env = root / "python venv"
            venv.EnvBuilder().create(env)
            python = env / ("Scripts/python.exe" if (env / "Scripts").exists() else "bin/python")
            site = subprocess.check_output(
                [python, "-I", "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
                text=True,
            ).strip()
            package = Path(site) / "daymark_memory"
            package.mkdir()
            (package / "daymark.py").write_text(
                """
import json, sys
args = json.load(sys.stdin)
if args.get('query') == 'error':
    sys.exit('secret diagnostic')
if args.get('query') == 'invalid':
    print('secret diagnostic')
else:
    print(json.dumps([sys.flags.isolated, sys.flags.dont_write_bytecode, sys.argv[1:], args]))
""",
                encoding="utf-8",
            )
            cfg = {
                "python": str(python),
                "home": str(root / "local data"),
                "tools": list(TOOLS.values()),
            }
            (target / "daymark.json").write_text(json.dumps(cfg), encoding="utf-8")
            subprocess.run(["node", "-e", CHECKS], cwd=target, check=True, timeout=30)


CHECKS = r"""
const assert = require("node:assert/strict");
const manifest = require("./openclaw.plugin.json");
const config = require("./daymark.json");
const plugin = require(require("./package.json").openclaw.extensions[0]);
const factories = new Map();
const register = () => plugin.register({
  registerTool(factory, {name}) {
    assert.equal(factory.contextVersion, 2);
    factories.set(name, factory);
  },
});
register();
assert.equal(manifest.id, plugin.id);
assert.equal(manifest.kind, undefined);
assert.deepEqual([...factories.keys()].sort(), ["daymark_read", "daymark_search"]);
assert.deepEqual(manifest.contracts.tools.sort(), [...factories.keys()].sort());
const local = {agentId:"main", senderIsOwner:true, oneShotCliRun:true, sandboxed:false,
               assertInvocationCurrent() {}};
(async () => {
  for (const [name, factory] of factories) {
    for (const bad of [{senderIsOwner:false}, {agentId:"other"}, {sandboxed:true},
                       {oneShotCliRun:false}, {messageChannel:"group"},
                       {memoryAudience:{kind:"conversation",agentId:"main"}},
                       {memoryAudience:{kind:"owner-private",agentId:"other"}}]) {
      assert.equal(factory.create({...local, ...bad}), null);
    }
    const tool = factory.create(local);
    assert.equal(tool.name, name);
    const args = {query:"读 ; $HOME", name:"daymark_write", home:"elsewhere", python:"ignored"};
    const result = await tool.execute("id", args);
    assert.deepEqual(JSON.parse(result.content[0].text),
        [1,1,["--home",config.home,"invoke",name],args]);
    for (const query of ["error","invalid"]) {
      const failed = await tool.execute("id", {query});
      assert.ok(JSON.parse(failed.content[0].text).error);
      assert.ok(!JSON.stringify(failed).includes("secret diagnostic"));
    }
    let checks = 0;
    const privateTool = factory.create({...local, oneShotCliRun:false,
        memoryAudience:{kind:"owner-private",agentId:"main"},
        assertMemoryAudienceCurrent(){ if (++checks > 1) throw Error("revoked"); }});
    await assert.rejects(privateTool.execute("id",{}), /revoked/);
  }
  config.tools[0].name = "daymark_write";
  require("node:fs").writeFileSync("daymark.json", JSON.stringify(config));
  assert.throws(register);
})().catch(error => { console.error(error); process.exitCode = 1; });
"""

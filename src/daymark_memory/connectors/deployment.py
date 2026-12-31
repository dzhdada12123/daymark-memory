"""Stage plugins next to a user's native plugins without editing host settings."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from .ledger import READ, TOOLS, Profile

ID = "daymark-ledger"
FILES = {
    "hermes": ("__init__.py", "plugin.yaml"),
    "openclaw": ("index.cjs", "package.json", "openclaw.plugin.json"),
}


def _host_dir(host):
    if host == "hermes":
        base = Path(os.environ.get("HERMES_HOME") or "~/.hermes")
        subdir = "plugins"
    else:
        home = Path(os.environ.get("OPENCLAW_HOME") or "~")
        base = Path(os.environ.get("OPENCLAW_STATE_DIR") or home / ".openclaw")
        subdir = "extensions"
    return base.expanduser().resolve() / subdir / ID


def probe(home):
    """Require that the exact isolated command can read this profile."""
    try:
        proc = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-m",
                "daymark_memory.daymark",
                "--home",
                str(home),
                "invoke",
                READ,
            ],
            input=b'{"name":"daymark-install-check"}',
            capture_output=True,
            timeout=10,
            check=True,
        )
        result = json.loads(proc.stdout)
        if result is None or isinstance(result, dict) and "text" in result:
            return
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    raise ValueError(
        "Check your Daymark profile and install the SDK in this Python virtual environment."
    )


def _files(host, home):
    src = Path(__file__).parent / host
    data = {name: (src / name).read_bytes() for name in FILES[host]}
    data["LICENSE"] = (src.parent / "LICENSE").read_bytes()
    config = dict(python=sys.executable, home=str(home), tools=list(TOOLS.values()))
    data["daymark.json"] = (json.dumps(config, indent=2) + "\n").encode()
    return data


def _check(dest, files):
    if dest.is_symlink():
        raise ValueError(f"Refusing plugin symlink at {dest}")
    if not dest.exists():
        return False
    if not dest.is_dir() or any(
        (dest / name).is_symlink()
        or not (dest / name).is_file()
        or (dest / name).read_bytes() != content
        for name, content in files.items()
    ):
        raise ValueError(
            f"Plugin files or profile differ at {dest}. Back up and move the old plugin first."
        )
    return True


def _run(cli, *args, capture=False):
    try:
        return subprocess.run(
            [cli, "plugins", *args],
            check=True,
            timeout=180,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture else None,
            text=True,
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(
            f"Host command failed: {Path(cli).name} plugins {' '.join(args)}. Check the host settings and retry."
        ) from exc


def _activate(host, cli, dest):
    _run(cli, "enable", ID)
    if host == "hermes":
        _run(cli, "doctor", ID, "--ci")
    else:
        # OpenClaw can exit zero for a disabled plugin or a failed import.
        raw = _run(cli, "inspect", ID, "--runtime", "--json", capture=True)
        try:
            plugin = json.loads(raw)["plugin"]
            ok = (
                plugin["id"] == ID
                and plugin["enabled"] is True
                and plugin["imported"] is True
                and plugin["status"] == "loaded"
                and set(plugin["toolNames"]) == set(TOOLS)
                and Path(plugin["rootDir"]).resolve() == dest.resolve()
            )
        except (ValueError, TypeError, KeyError):
            ok = False
        if not ok:
            raise ValueError(
                f"OpenClaw did not load the expected plugin and tools. Check openclaw plugins inspect {ID} --runtime --json"
            )
    print(f"{host} plugin enabled and verified.")


def manage(command, target, home):
    hosts = list(FILES) if target == "both" else [target]
    clis = {}
    if command in ("install", "uninstall"):
        for host in hosts:
            cli = shutil.which(host)
            if cli is None:
                raise ValueError(f"Missing {host} on PATH. Install the host CLI first.")
            clis[host] = cli
    adding = command in ("connect", "install")
    # Validate both destinations before making changes to either one.
    plan = []
    for host in hosts:
        dest = _host_dir(host)
        files = _files(host, home)
        installed = _check(dest, files)
        if command == "doctor" and not installed:
            raise ValueError(f"{host} plugin files missing. Run connect first.")
        plan.append((host, dest, files, installed))
    if adding:
        Profile.setup(home)
    if adding or command == "doctor":
        probe(home)
    for host, dest, files, installed in plan:
        if adding:
            if not installed:
                dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with TemporaryDirectory(dir=dest.parent, prefix=".daymark-") as tmp:
                    for name, content in files.items():
                        (Path(tmp) / name).write_bytes(content)
                    Path(tmp).rename(dest)
            print(f"{host} plugin files ready at {dest}", flush=True)
            if command == "install":
                _activate(host, clis[host], dest)
            else:
                print(f"Enable in the same personal profile with   {host} plugins enable {ID}")
        elif command in ("disconnect", "uninstall"):
            if installed:
                if command == "uninstall":
                    _run(clis[host], "disable", ID)
                for name in files:
                    (dest / name).unlink()
                if not any(dest.iterdir()):
                    dest.rmdir()
            print(f"{host} plugin files removed. Daymark data retained.")
        else:
            print(f"{host} plugin files and isolated SDK read OK. Check activation in the host.")
    if adding:
        print(
            "Restart your local session after enabling. Use a dedicated single-user host profile."
        )

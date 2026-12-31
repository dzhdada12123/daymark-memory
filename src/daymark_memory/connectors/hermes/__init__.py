"""Hermes tool plugin installed beside a host-owned daymark.json binding."""

import json
import subprocess
from pathlib import Path

_LOCAL = ("cli", "tui")


def _handler(ctx, command):
    # Capture the entire command before registration. Session metadata and
    # model arguments can never select an interpreter, profile or operation.
    def handle(args, **_context):
        try:
            # A saved Hermes toolset can override platform defaults.
            if ctx.session_surface() not in _LOCAL:
                return json.dumps({"error": "Daymark requires a private CLI or TUI session."})
            result = subprocess.run(
                command,
                input=json.dumps(args, allow_nan=False).encode("utf-8"),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=True,
            )
            return json.dumps(json.loads(result.stdout), ensure_ascii=False, allow_nan=False)
        except (OSError, subprocess.SubprocessError, TypeError, ValueError, RecursionError):
            # Hermes forwards handler errors to the model. Keep paths and
            # interpreter diagnostics local even when the SDK is unavailable.
            return json.dumps({"error": "Daymark lookup failed. Check the local installation."})

    return handle


def register(ctx):
    config = json.loads(Path(__file__).with_name("daymark.json").read_text(encoding="utf-8"))
    python, home, tools = config["python"], config["home"], config["tools"]
    if not Path(python).is_absolute() or not Path(home).is_absolute():
        raise ValueError("Daymark requires absolute paths")
    if sorted(tool["name"] for tool in tools) != ["daymark_read", "daymark_search"]:
        raise ValueError("Daymark requires exactly two read-only tools")
    for tool in tools:
        name = tool["name"]
        command = [
            python,
            "-I",
            "-B",
            "-m",
            "daymark_memory.daymark",
            "--home",
            home,
            "invoke",
            name,
        ]
        ctx.register_tool(
            name=name,
            toolset="daymark",
            schema=tool,
            handler=_handler(ctx, command),
            default_platforms=_LOCAL,
            strict_args=True,
        )

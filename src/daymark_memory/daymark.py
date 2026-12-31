"""Command line for local Daymark operators and the fixed read-only plugin RPC."""

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

from . import Key, Layer
from .connectors import deployment
from .connectors.ledger import TOOLS, Profile, text_field, timestamp

_INPUT_LIMIT = 65536
_RECORD_LIMIT = 200_000


def _parser():
    cli = argparse.ArgumentParser(prog="daymark", description=__doc__, allow_abbrev=False)
    cli.add_argument(
        "--home",
        type=Path,
        default=os.environ.get("DAYMARK_HOME") or "~/.daymark",
        help="personal Daymark directory (default ~/.daymark)",
    )
    commands = cli.add_subparsers(dest="command", required=True)
    for action, help_text in (
        ("install", "install, enable and verify through each host CLI"),
        ("uninstall", "disable and remove matching plugin files, retaining Daymark data"),
        ("connect", "install plugin files and print activation commands"),
        ("doctor", "check plugin files and perform an isolated SDK read"),
        ("disconnect", "remove matching plugin files after disabling in the host"),
    ):
        p = commands.add_parser(action, help=help_text, allow_abbrev=False)
        p.add_argument("host", choices=[*deployment.FILES, "both"])
    p = commands.add_parser(
        "bind", help="bind a fresh profile to selected facts in an existing SDK file, read only"
    )
    p.add_argument("--database", type=Path, required=True)
    p.add_argument("--user", required=True)
    p.add_argument("--scope", required=True)
    p.add_argument(
        "--allow",
        action="append",
        required=True,
        help="authorized fact name, repeat for more names",
    )
    for action, help_text in (
        ("remember", "save one confirmed fact or transcript from stdin"),
        ("forget", "delete all revisions of one named record"),
    ):
        p = commands.add_parser(action, help=help_text, allow_abbrev=False)
        p.add_argument("name")
        p.add_argument("--confirm", action="store_true", required=True)
        if action == "remember":
            p.add_argument("--at", help="effective timestamp (ISO 8601 with zone)")
    p = commands.add_parser("invoke", help="read tool arguments as a UTF-8 JSON object from stdin")
    p.add_argument("tool", choices=list(TOOLS))
    return cli


def _invoke(home, tool):
    # Model-facing failures never include the command line, paths, SQL or inputs.
    try:
        raw = sys.stdin.buffer.read(_INPUT_LIMIT + 1)
        if len(raw) > _INPUT_LIMIT:
            raise ValueError("oversized input")
        args = json.loads(raw.decode("utf-8"))
        result = Profile.load(home).lookup(tool, args)
    except (ValueError, TypeError, OverflowError, RecursionError):
        result = {
            "error": "Invalid Daymark request or profile. Check the fields and timestamp zones."
        }
    except (OSError, sqlite3.Error):
        result = {"error": "Daymark is unavailable. Check the local installation."}
    print(json.dumps(result, ensure_ascii=True))


def _change(home, args):
    name = text_field(args.name)
    if args.command == "remember":
        when = timestamp(args.at) if args.at is not None else None
        value = text_field(sys.stdin.read(_RECORD_LIMIT + 1), _RECORD_LIMIT)
        profile = Profile.setup(home)
        with profile.open(write=True) as db:
            db.remember(
                Key(Layer.FACT, name, profile.scope),
                value,
                at=when,
                source="daymark-cli",
                confirmed=True,
            )
        print("Saved.")
    else:
        profile = Profile.load(home)
        with profile.open(write=True) as db:
            deleted = db.forget(Key(Layer.FACT, name, profile.scope))
        print(f"Deleted {deleted} fact revision(s).")


def main(argv=None):
    args = _parser().parse_args(argv)
    home = args.home.expanduser().resolve()
    try:
        if args.command == "invoke":
            _invoke(home, args.tool)
        elif args.command == "bind":
            Profile.setup(
                home,
                binding=dict(
                    database=str(args.database.expanduser().resolve()),
                    user=args.user,
                    scope=args.scope,
                    allow=args.allow,
                ),
            )
            print("Read-only binding ready.")
        elif args.command in ("remember", "forget"):
            _change(home, args)
        else:
            deployment.manage(args.command, args.host, home)
    except (OSError, ValueError, TypeError, OverflowError, sqlite3.Error) as exc:
        print(f"daymark: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

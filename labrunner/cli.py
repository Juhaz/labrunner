"""The labrunner command. All API and game rules live in the library."""

import argparse
import asyncio
import getpass
import json
import os
import sys
from pathlib import Path
from typing import Any

from . import demo, display
from .client import LabRunner
from .errors import LabError
from .models import Stage
from .session import logout, read_session, save_session

_PUBLIC = {"show", "stage", "journals", "search"}


def parser() -> argparse.ArgumentParser:
    # Accept global flags before or after a subcommand without resetting earlier flags.
    common = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    common.add_argument("--json", action="store_true", help="emit JSON on stdout")
    common.add_argument(
        "--debug",
        action="store_true",
        help="print HTTP requests and responses with credentials redacted to stderr",
    )
    common.add_argument("--demo", action="store_true", help="run a fictional offline adventure")
    common.add_argument("--anonymous", action="store_true", help="ignore sessions for public reads")
    root = argparse.ArgumentParser(
        prog="labrunner",
        parents=[common],
        description="Live commands require LABRUNNER_CONSUMER_KEY. IDs are optional in demo mode.",
        epilog="Try labrunner --demo stage, then labrunner --demo check and enter lantern.",
    )
    commands = root.add_subparsers(dest="command", required=True, metavar="command")
    descriptions = {
        "login": "Sign in and save tokens locally (POSIX)",
        "refresh": "Refresh saved tokens explicitly (experimental)",
        "logout": "Remove the local session file",
        "me": "Read the signed-in account GUID",
        "show": "Show an adventure and its stage IDs",
        "stage": "Show question, location and available answer hashes",
        "journals": "List journals for completed stages",
        "search": "Search for adventures (experimental JSON)",
        "nearby": "Search for stages excluding the given adventure (experimental JSON)",
        "check": "Check one answer locally after reading account and stage",
        "submit": "Check and send one answer, which may change live progress",
    }
    for name, description in descriptions.items():
        cmd = commands.add_parser(name, parents=[common], help=description, description=description)
        if name == "login":
            cmd.add_argument("username")
        if name in {"show", "stage", "journals", "nearby", "check", "submit"}:
            cmd.add_argument("adventure", nargs="?", help="adventure GUID")
        if name in {"stage", "check", "submit"}:
            cmd.add_argument("stage", nargs="?", help="stage GUID")
        if name == "show":
            cmd.add_argument(
                "--hashes",
                action="store_true",
                help="show available answer hashes under each stage and flag missing hashes",
            )
        if name in {"stage", "show"}:
            cmd.add_argument(
                "--fields",
                action="store_true",
                help="list original stage field names only, without values",
            )
        if name in {"check", "submit"}:
            cmd.add_argument("--fix", type=Path, help="current GeolocationPosition JSON file")
        if name == "submit":
            cmd.add_argument("--confirm", action="store_true", help="authorize one submission")
        if name in {"nearby", "search"}:
            cmd.add_argument("--lat", required=True, type=float, help="latitude")
            cmd.add_argument("--lon", required=True, type=float, help="longitude")
            cmd.add_argument("--radius", required=True, type=float, help="final radius in metres")
        if name == "search":
            cmd.add_argument("--take", type=int, default=25, help="result count (default 25)")
    return root


def _secret(label: str) -> str:
    if sys.stdin.isatty():
        return getpass.getpass(label + ": ")
    return sys.stdin.read().removesuffix("\n")


def _consumer_key() -> str:
    key = os.environ.get("LABRUNNER_CONSUMER_KEY")
    if not key:
        raise LabError("input", "Set LABRUNNER_CONSUMER_KEY or use --demo.")
    return key


def _debug(message: str) -> None:
    print(message, file=sys.stderr)


def _client(args: argparse.Namespace) -> LabRunner:
    trace = _debug if args.debug else None
    if args.demo:
        return demo.client(trace=trace)
    key = _consumer_key()
    token = None
    if not args.anonymous and args.command not in {"login", "refresh"}:
        token = os.environ.get("LABRUNNER_ACCESS_TOKEN")
        if token is None and (saved := read_session()):
            token = saved.access_token
    return LabRunner(key, token, trace=trace)


def _validate(args: argparse.Namespace) -> None:
    if args.anonymous and (args.demo or args.command not in _PUBLIC):
        raise LabError("input", "Use --anonymous only for live public reads.")
    if args.demo and args.command in {"login", "refresh", "logout"}:
        raise LabError("input", "The demo has its own temporary session.")
    if args.command == "submit" and not args.confirm:
        raise LabError("input", "Pass --confirm to submit an answer.")
    if args.command in {"check", "submit"} and not args.demo and not args.fix:
        raise LabError("input", "Provide a current location with --fix FILE.")
    for name, default in (("adventure", demo.ADVENTURE), ("stage", demo.STAGE)):
        if hasattr(args, name) and not getattr(args, name):
            if not args.demo:
                raise LabError("input", f"Missing {name} GUID.")
            setattr(args, name, default)


def _report_missing_hashes(api: LabRunner, stages: list[Stage]) -> None:
    missing = [
        s for s in stages if not (s.find_code_hash_base16_v2 or s.answer_code_hashes_base16_v2)
    ]
    if not missing:
        return
    if api.has_access_token:
        hint = "A bearer token was sent. Use --fields to inspect the returned stage field names."
    else:
        hint = "Anonymous request. Sign in with labrunner login and omit --anonymous."
    print(
        f"No usable V2 answer hashes for {len(missing)} of {len(stages)} stages. {hint}",
        file=sys.stderr,
    )


async def run(args: argparse.Namespace) -> int:
    def emit(value: Any, human: str | None = None) -> None:
        print(display.as_json(value) if args.json or human is None else display.clean(human))

    _validate(args)
    cmd = args.command
    if args.demo:
        print("Offline demo · no network or saved changes", file=sys.stderr)
    if cmd == "logout":
        logout()
        emit({"saved": False}, "Local session removed. Environment variables are unchanged.")
        return 0

    async with _client(args) as api:
        if cmd == "login":
            session = await api.login(args.username, _secret("Password"))
            save_session(session)
            emit({"saved": True, **session.wire()}, "Session saved locally.")
        elif cmd == "refresh":
            saved = read_session()
            if not saved or not saved.refresh_token:
                raise LabError("auth", "No saved refresh token. Sign in again.")
            session = await api.refresh(saved.refresh_token)
            save_session(session)
            emit(
                {"saved": True, "hasRefreshToken": bool(session.refresh_token), **session.wire()},
                "Saved refreshed session."
                if session.refresh_token
                else "Saved access token only. Sign in again for the next renewal.",
            )
        elif cmd == "me":
            account = await api.me()
            emit(account, account.public_guid)
        elif cmd == "show":
            detail = await api.adventure(args.adventure)
            if args.fields:
                emit(sorted({key for s in detail.stage_summaries for key in s.source_fields}))
            else:
                if args.hashes:
                    _report_missing_hashes(api, detail.stage_summaries)
                emit(detail, display.adventure(detail, include_hashes=args.hashes))
        elif cmd == "stage":
            stage = await api.stage(args.adventure, args.stage)
            if args.fields:
                emit(sorted(stage.source_fields))
            else:
                _report_missing_hashes(api, [stage])
                emit(stage, display.stage(stage))
        elif cmd == "journals":
            entries = await api.journals(args.adventure)
            rendered = "\n\n".join(f"{e.title or e.id}\n{display.journal(e)}" for e in entries)
            emit(entries, rendered or "No completed journals available.")
        elif cmd in {"nearby", "search"}:
            area = {"latitude": args.lat, "longitude": args.lon, "radius_in_meters": args.radius}
            if cmd == "nearby":
                emit(await api.nearby(args.adventure, **area))
            else:
                emit(await api.search(take=args.take, **area))
        elif cmd in {"check", "submit"}:
            answer = _secret("Answer")
            try:
                position = (
                    demo.position()
                    if args.demo
                    else json.loads(args.fix.read_text(encoding="utf-8"))
                )
            except (OSError, ValueError):
                raise LabError("input", "Unable to read location JSON from --fix FILE.") from None
            if cmd == "check":
                match = await api.check_answer(args.adventure, args.stage, answer, position)
                emit(
                    {"matches": match},
                    ("Local match." if match else "No match.") + " Nothing submitted.",
                )
                return 0 if match else 1
            result = await api.submit_answer(args.adventure, args.stage, answer, position)
            emit(
                result,
                "Submission response (reload the adventure to verify progress)\n"
                + display.as_json(result),
            )
    return 0


def main(argv: list[str] | None = None) -> int:
    try:
        return asyncio.run(
            run(
                parser().parse_args(
                    argv,
                    namespace=argparse.Namespace(
                        json=False, demo=False, anonymous=False, debug=False
                    ),
                )
            )
        )
    except LabError as exc:
        print(f"{exc.code}: {exc}", file=sys.stderr)
        return 2 if exc.code == "input" else 1
    except (KeyboardInterrupt, EOFError):
        print("Command interrupted.", file=sys.stderr)
        return 130

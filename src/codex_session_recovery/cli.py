"""Command-line interface for Codex session recovery."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from . import __version__
from . import recovery
from .restart import restart_client


def default_codex_home() -> Path:
    return Path.home() / ".codex"


def load_latest(codex_home: Path) -> dict:
    status_file = codex_home / "session-recovery" / "latest.json"
    if not status_file.exists():
        return {"status": "missing", "status_file": str(status_file)}
    try:
        return json.loads(status_file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        return {"status": "invalid_json", "error": str(error), "status_file": str(status_file)}


def print_status(payload: dict) -> None:
    keys = [
        "status",
        "session_file_count",
        "thread_rows_after",
        "provider_rebinding_count",
        "provider_history_audited_count",
        "provider_history_migrated_count",
        "provider_migration_blocked_count",
        "project_assignment_status",
        "project_assignment_count_after",
        "sidebar_order_status",
        "restart_required",
        "restart_reason",
        "unresolved_after",
    ]
    compact = {key: payload.get(key) for key in keys if key in payload}
    print(json.dumps(compact, ensure_ascii=False, indent=2, sort_keys=True))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="codex-session-recovery")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument(
        "--codex-home",
        default=str(default_codex_home()),
        help="Codex home directory. Defaults to ~/.codex.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    rebuild = subparsers.add_parser("rebuild", help="Audit and repair local session state.")
    rebuild.add_argument("--reason", default="manual")
    rebuild.add_argument(
        "--restart-if-required",
        action="store_true",
        help="Restart the desktop client only when recovery reports restart_required=true.",
    )

    subparsers.add_parser("status", help="Print the latest recovery status.")
    subparsers.add_parser("restart-client", help="Restart the desktop client for this OS.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    codex_home = Path(args.codex_home).expanduser()

    if args.command == "status":
        print_status(load_latest(codex_home))
        return 0

    if args.command == "restart-client":
        return restart_client(codex_home)

    if args.command == "rebuild":
        if args.reason in recovery.NON_TRIGGER_REASONS:
            print(
                json.dumps(
                    {"status": "skipped_non_trigger", "reason": args.reason},
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                )
            )
            return 0
        recovery.configure_paths(codex_home)
        exit_code = recovery.run_recovery(args.reason)
        payload = load_latest(codex_home)
        print_status(payload)
        if args.restart_if_required and payload.get("restart_required") is True:
            restart_code = restart_client(codex_home)
            return restart_code if restart_code else exit_code
        return exit_code

    parser.error("unknown command")
    return 2


if __name__ == "__main__":
    sys.exit(main())

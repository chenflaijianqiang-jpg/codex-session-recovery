#!/usr/bin/env python3
"""Compatibility wrapper for the Codex skill."""

from codex_session_recovery.cli import main


if __name__ == "__main__":
    raise SystemExit(main(["rebuild", "--reason", "skill-invocation"]))

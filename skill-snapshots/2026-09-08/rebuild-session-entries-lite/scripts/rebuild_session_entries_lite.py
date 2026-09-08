#!/usr/bin/env python3
"""Run the preserved session recovery core in lightweight mapping-only mode."""

import argparse
import os
from pathlib import Path
import sys


CODEX_HOME = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
EMBEDDED_CORE = Path(__file__).with_name("rebuild_session_entries_core.py")
INSTALLED_FULL_CORE = (
    CODEX_HOME
    / "skills"
    / "rebuild-session-entries"
    / "scripts"
    / "rebuild_session_entries.py"
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reason", default="manual-lite")
    args = parser.parse_args()
    core_script = EMBEDDED_CORE if EMBEDDED_CORE.is_file() else INSTALLED_FULL_CORE
    os.execv(
        sys.executable,
        [
            sys.executable,
            str(core_script),
            "--reason",
            args.reason,
            "--mode",
            "mapping-only",
        ],
    )


if __name__ == "__main__":
    main()

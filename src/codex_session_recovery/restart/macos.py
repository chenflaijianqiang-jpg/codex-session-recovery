"""macOS restart support."""

from __future__ import annotations

from pathlib import Path
import subprocess


def restart_client(codex_home: Path) -> int:
    log_file = codex_home / "session-recovery" / "restart.log"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    script = """
tell application "ChatGPT" to quit
delay 4
tell application "ChatGPT" to activate
"""
    with log_file.open("a", encoding="utf-8") as handle:
        completed = subprocess.run(
            ["/usr/bin/osascript", "-e", script],
            stdout=handle,
            stderr=handle,
            check=False,
        )
    return completed.returncode

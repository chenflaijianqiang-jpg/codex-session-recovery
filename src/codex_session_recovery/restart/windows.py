"""Windows restart support placeholder."""

from __future__ import annotations

from pathlib import Path


def restart_client(codex_home: Path) -> int:
    print(
        "Automatic Windows restart is not enabled in v0.1. "
        "Close and reopen the ChatGPT desktop client if restart_required=true."
    )
    return 0

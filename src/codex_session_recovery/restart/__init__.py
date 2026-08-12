"""Desktop client restart adapters."""

from __future__ import annotations

from pathlib import Path
import platform


def restart_client(codex_home: Path) -> int:
    system = platform.system()
    if system == "Darwin":
        from .macos import restart_client as restart_macos_client

        return restart_macos_client(codex_home)
    if system == "Windows":
        from .windows import restart_client as restart_windows_client

        return restart_windows_client(codex_home)
    from .linux import restart_client as restart_linux_client

    return restart_linux_client(codex_home)

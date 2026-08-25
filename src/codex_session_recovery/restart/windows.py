"""Windows desktop-client restart support."""

from __future__ import annotations

from pathlib import Path
import subprocess


POWERSHELL_RESTART_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$processes = @(Get-Process -Name ChatGPT,Codex -ErrorAction SilentlyContinue)
$paths = @(
    $processes |
        ForEach-Object {
            try { $_.Path } catch { $null }
        } |
        Where-Object { $_ } |
        Select-Object -Unique
)
$startApp = Get-StartApps |
    Where-Object { $_.Name -match '^(ChatGPT|Codex)$' } |
    Select-Object -First 1

if ($processes.Count -gt 0) {
    $processes | Stop-Process -Force -ErrorAction Stop
    Start-Sleep -Seconds 4
}

if ($paths.Count -gt 0) {
    foreach ($path in $paths) {
        Start-Process -FilePath $path -ErrorAction Stop
    }
} elseif ($null -ne $startApp) {
    Start-Process -FilePath 'explorer.exe' `
        -ArgumentList ('shell:AppsFolder\' + $startApp.AppID) `
        -ErrorAction Stop
} else {
    throw 'ChatGPT or Codex desktop app could not be located for restart.'
}
""".strip()


def restart_client(codex_home: Path) -> int:
    log_file = codex_home / "session-recovery" / "restart.log"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    command = [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        POWERSHELL_RESTART_SCRIPT,
    ]
    with log_file.open("a", encoding="utf-8") as handle:
        completed = subprocess.run(
            command,
            stdout=handle,
            stderr=handle,
            check=False,
        )
    return completed.returncode

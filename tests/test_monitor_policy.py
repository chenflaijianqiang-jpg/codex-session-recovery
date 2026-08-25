import os
from pathlib import Path
import subprocess
import platform

import pytest


MONITOR = Path(__file__).parents[1] / "skills/rebuild-session-entries/scripts/monitor.zsh"


@pytest.mark.skipif(platform.system() == "Windows", reason="requires zsh")
def test_same_process_runs_once_and_new_process_runs_again(tmp_path):
    calls = tmp_path / "calls.txt"
    command = tmp_path / "fake-recovery"
    command.write_text("#!/bin/zsh\nprint -r -- \"$@\" >> \"$RECOVERY_TEST_LOG\"\n", encoding="utf-8")
    command.chmod(0o755)
    env = {
        **os.environ,
        "CODEX_RECOVERY_COMMAND": str(command),
        "CODEX_RECOVERY_CLIENT_PID_FILE": str(tmp_path / "last.pid"),
        "CODEX_RECOVERY_MONITOR_ONCE": "1",
        "CODEX_RECOVERY_START_DELAY": "0",
        "RECOVERY_TEST_LOG": str(calls),
    }
    for pid in ("100", "100", "200"):
        subprocess.run(["/bin/zsh", str(MONITOR)], env={**env, "CODEX_RECOVERY_FIXED_CLIENT_PID": pid}, check=True)
    lines = calls.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert all(line.endswith("rebuild --reason client-start") for line in lines)
    assert "agent-start" not in calls.read_text(encoding="utf-8")


@pytest.mark.skipif(platform.system() != "Windows", reason="requires Windows PowerShell")
def test_windows_monitor_runs_once_per_client_pid(tmp_path):
    monitor = Path(__file__).parents[1] / "skills/rebuild-session-entries/scripts/monitor.ps1"
    calls = tmp_path / "calls.txt"
    command = tmp_path / "fake-recovery.cmd"
    command.write_text('@echo %*>>"%RECOVERY_TEST_LOG%"\n', encoding="utf-8")
    env = {
        **os.environ,
        "CODEX_RECOVERY_COMMAND": str(command),
        "CODEX_RECOVERY_CLIENT_PID_FILE": str(tmp_path / "last.pid"),
        "CODEX_RECOVERY_MONITOR_ONCE": "1",
        "CODEX_RECOVERY_START_DELAY": "0",
        "RECOVERY_TEST_LOG": str(calls),
    }
    for pid in ("100", "100", "200"):
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(monitor)],
            env={**env, "CODEX_RECOVERY_FIXED_CLIENT_PID": pid},
            check=True,
        )
    lines = calls.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert all(line.endswith("rebuild --reason client-start") for line in lines)

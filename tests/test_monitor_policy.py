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


@pytest.mark.skipif(platform.system() != "Windows", reason="requires Windows PowerShell")
def test_windows_monitor_detects_second_client_without_repeating_snapshot(tmp_path):
    monitor = Path(__file__).parents[1] / "skills/rebuild-session-entries/scripts/monitor.ps1"
    calls = tmp_path / "calls.txt"
    command = tmp_path / "fake-recovery.cmd"
    command.write_text('@echo %*>>"%RECOVERY_TEST_LOG%"\n', encoding="utf-8")
    env = {
        **os.environ,
        "CODEX_RECOVERY_COMMAND": str(command),
        "CODEX_RECOVERY_CLIENT_PID_FILE": str(tmp_path / "clients.txt"),
        "CODEX_RECOVERY_MONITOR_ONCE": "1",
        "CODEX_RECOVERY_START_DELAY": "0",
        "RECOVERY_TEST_LOG": str(calls),
    }
    for snapshot in ("ChatGPT:100", "ChatGPT:100;Codex:200", "ChatGPT:100;Codex:200"):
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(monitor)],
            env={**env, "CODEX_RECOVERY_FIXED_CLIENT_SNAPSHOT": snapshot},
            check=True,
        )
    assert len(calls.read_text(encoding="utf-8").splitlines()) == 2


@pytest.mark.skipif(platform.system() != "Windows", reason="requires Windows PowerShell")
def test_windows_monitor_retries_same_pid_after_recovery_failure(tmp_path):
    monitor = Path(__file__).parents[1] / "skills/rebuild-session-entries/scripts/monitor.ps1"
    calls = tmp_path / "calls.txt"
    command = tmp_path / "failing-recovery.cmd"
    command.write_text('@echo call>>"%RECOVERY_TEST_LOG%"\n@exit /b 7\n', encoding="utf-8")
    pid_file = tmp_path / "clients.txt"
    env = {
        **os.environ,
        "CODEX_RECOVERY_COMMAND": str(command),
        "CODEX_RECOVERY_CLIENT_PID_FILE": str(pid_file),
        "CODEX_RECOVERY_MONITOR_ONCE": "1",
        "CODEX_RECOVERY_START_DELAY": "0",
        "CODEX_RECOVERY_FIXED_CLIENT_PID": "100",
        "RECOVERY_TEST_LOG": str(calls),
    }
    for _ in range(2):
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(monitor)],
            env=env,
            check=True,
        )
    assert calls.read_text(encoding="utf-8").splitlines() == ["call", "call"]
    assert not pid_file.exists()

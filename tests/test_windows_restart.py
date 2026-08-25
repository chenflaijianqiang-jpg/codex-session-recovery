from pathlib import Path
import subprocess

from codex_session_recovery.restart import windows


def test_windows_restart_stops_and_reopens_detected_client(tmp_path, monkeypatch):
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(windows.subprocess, "run", fake_run)

    assert windows.restart_client(tmp_path / ".codex") == 0
    command = captured["command"]
    assert command[:4] == [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
    ]
    script = command[-1]
    assert "Get-Process" in script
    assert "Stop-Process" in script
    assert "Get-StartApps" in script
    assert "shell:AppsFolder" in script
    assert captured["kwargs"]["check"] is False
    assert (tmp_path / ".codex/session-recovery/restart.log").exists()


def test_windows_restart_propagates_powershell_failure(tmp_path, monkeypatch):
    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(command, 7)

    monkeypatch.setattr(windows.subprocess, "run", fake_run)
    assert windows.restart_client(tmp_path / ".codex") == 7


def test_windows_monitor_is_restart_only_and_bundled():
    root = Path(__file__).parents[1]
    monitor = root / "skills/rebuild-session-entries/scripts/monitor.ps1"
    text = monitor.read_text(encoding="utf-8")
    assert "client-start" in text
    assert "agent-start" not in text
    assert "last-client.pid" in text
    assert "CODEX_RECOVERY_FIXED_CLIENT_PID" in text
    assert "CODEX_RECOVERY_FIXED_CLIENT_SNAPSHOT" in text
    assert "$LASTEXITCODE" in text
    assert "Get-CimInstance" in text
    assert "--type=" in text
    assert '"skills/rebuild-session-entries/scripts/monitor.ps1"' in (
        root / "pyproject.toml"
    ).read_text(encoding="utf-8")

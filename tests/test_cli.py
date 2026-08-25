import json

from codex_session_recovery import cli
from codex_session_recovery import __version__


def test_release_version_is_0_2_1():
    assert __version__ == "0.2.1"


def test_status_reads_latest(tmp_path, capsys):
    codex_home = tmp_path / ".codex"
    status_dir = codex_home / "session-recovery"
    status_dir.mkdir(parents=True)
    (status_dir / "latest.json").write_text(
        json.dumps(
            {
                "status": "ok",
                "session_file_count": 2,
                "thread_rows_after": 2,
                "restart_required": False,
                "unresolved_after": [],
            }
        ),
        encoding="utf-8",
    )

    exit_code = cli.main(["--codex-home", str(codex_home), "status"])

    assert exit_code == 0
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "ok"
    assert output["session_file_count"] == 2


def test_status_handles_missing_latest(tmp_path, capsys):
    exit_code = cli.main(["--codex-home", str(tmp_path / ".codex"), "status"])

    assert exit_code == 0
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "missing"


def test_agent_start_reason_does_not_scan_or_write_status(tmp_path, capsys):
    codex_home = tmp_path / ".codex"
    cli.main(["--codex-home", str(codex_home), "rebuild", "--reason", "agent-start"])
    assert json.loads(capsys.readouterr().out) == {
        "reason": "agent-start",
        "status": "skipped_non_trigger",
    }
    assert not (codex_home / "session-recovery/latest.json").exists()
    assert not (codex_home / "session-recovery/recovery.log.jsonl").exists()

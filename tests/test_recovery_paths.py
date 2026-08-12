from codex_session_recovery import recovery


def test_configure_paths_uses_supplied_codex_home(tmp_path):
    codex_home = tmp_path / "custom-codex"

    recovery.configure_paths(codex_home)

    assert recovery.CODEX_DIR == codex_home
    assert recovery.STATE_DB == codex_home / "state_5.sqlite"
    assert recovery.STATUS_FILE == codex_home / "session-recovery" / "latest.json"

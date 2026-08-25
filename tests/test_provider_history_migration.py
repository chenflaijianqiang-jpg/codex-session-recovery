import json
import sqlite3
from pathlib import Path

from codex_session_recovery import recovery


def write_rollout(path, payloads, provider="custom"):
    rows = [{"type": "session_meta", "payload": {"id": "test", "model_provider": provider}}]
    rows.extend({"type": "response_item", "payload": payload} for payload in payloads)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def payloads(path):
    return [
        row["payload"]
        for row in map(json.loads, path.read_text(encoding="utf-8").splitlines())
        if row["type"] == "response_item"
    ]


def test_known_custom_ids_and_metadata_are_migrated(tmp_path):
    rollout = tmp_path / "rollout-test.jsonl"
    write_rollout(rollout, [{"type": "message", "id": "resp_abc_msg", "content": []}])
    report = recovery.audit_provider_history(rollout, "openai")
    assert report["status"] == "migratable"
    recovery.rewrite_provider_history(rollout, report)
    assert payloads(rollout)[0]["id"] == "msg_abc"
    assert recovery.audit_provider_history(rollout, "openai")["status"] == "compatible"


def test_failed_empty_tool_pair_is_removed(tmp_path):
    rollout = tmp_path / "rollout-test.jsonl"
    write_rollout(rollout, [
        {"type": "function_call", "id": "fc_bad", "name": "", "call_id": "bad"},
        {"type": "function_call_output", "id": "fco_bad", "call_id": "bad", "output": "unsupported call: "},
        {"type": "message", "id": "resp_keep_msg", "content": [{"text": "keep"}]},
    ])
    report = recovery.audit_provider_history(rollout, "openai")
    recovery.rewrite_provider_history(rollout, report)
    assert [item["type"] for item in payloads(rollout)] == ["message"]


def test_meaningful_empty_tool_output_blocks_migration(tmp_path):
    rollout = tmp_path / "rollout-test.jsonl"
    write_rollout(rollout, [
        {"type": "function_call", "id": "fc_bad", "name": "", "call_id": "bad"},
        {"type": "function_call_output", "id": "fco_bad", "call_id": "bad", "output": "valuable"},
    ])
    assert recovery.audit_provider_history(rollout, "openai")["status"] == "blocked"


def test_unknown_custom_message_id_blocks_migration(tmp_path):
    rollout = tmp_path / "rollout-test.jsonl"
    write_rollout(rollout, [{"type": "message", "id": "item_legacy", "content": []}])
    report = recovery.audit_provider_history(rollout, "openai")
    assert report["status"] == "blocked"
    assert "unsupported_message_id:item_legacy" in report["blockers"]


def test_native_openai_history_is_unchanged(tmp_path):
    rollout = tmp_path / "rollout-test.jsonl"
    write_rollout(rollout, [{"type": "message", "id": "msg_native", "content": []}], provider="openai")
    before = rollout.read_bytes()
    report = recovery.audit_provider_history(rollout, "openai")
    assert report["status"] == "compatible"
    assert rollout.read_bytes() == before


def test_batch_migration_creates_backup_manifest(tmp_path):
    rollout = tmp_path / "rollout-test.jsonl"
    codex_home = tmp_path / ".codex"
    recovery.configure_paths(codex_home)
    recovery.RECOVERY_DIR.mkdir(parents=True)
    write_rollout(rollout, [{"type": "message", "id": "resp_backup_msg", "content": []}])
    result = {}
    recovery.migrate_provider_histories({"test": rollout}, "openai", result)
    backup_dir = Path(result["provider_history_backup_dir"])
    manifest = json.loads((backup_dir / "manifest.json").read_text(encoding="utf-8"))
    assert "resp_backup_msg" in Path(manifest["files"][0]["backup_path"]).read_text(encoding="utf-8")
    assert "msg_backup" in rollout.read_text(encoding="utf-8")


def test_migration_preserves_rollout_mtime(tmp_path):
    rollout = tmp_path / "rollout-test.jsonl"
    write_rollout(rollout, [{"type": "message", "id": "resp_old_msg", "content": []}])
    old_mtime_ns = 1_600_000_000_123_456_789
    rollout.touch()
    import os
    os.utime(rollout, ns=(old_mtime_ns, old_mtime_ns))
    filesystem_mtime_ns = rollout.stat().st_mtime_ns
    report = recovery.audit_provider_history(rollout, "openai")
    recovery.rewrite_provider_history(rollout, report)
    assert rollout.stat().st_mtime_ns == filesystem_mtime_ns


def test_malformed_json_blocks_migration(tmp_path):
    rollout = tmp_path / "rollout-test.jsonl"
    write_rollout(rollout, [{"type": "message", "id": "msg_native", "content": []}])
    with rollout.open("a", encoding="utf-8") as handle:
        handle.write("{not-json}\n")
    report = recovery.audit_provider_history(rollout, "openai")
    assert report["status"] == "blocked"
    assert "malformed_json:line_3" in report["blockers"]


def test_function_id_collision_blocks_migration(tmp_path):
    rollout = tmp_path / "rollout-test.jsonl"
    write_rollout(rollout, [
        {"type": "function_call", "id": "ctc_same", "name": "one", "call_id": "one"},
        {"type": "function_call", "id": "fc_same", "name": "two", "call_id": "two"},
    ])
    report = recovery.audit_provider_history(rollout, "openai")
    assert report["status"] == "blocked"
    assert "function_id_collision:ctc_same" in report["blockers"]


def test_invalid_requested_provider_stops_before_writes(tmp_path):
    codex_home = tmp_path / ".codex"
    codex_home.mkdir()
    (codex_home / "config.toml").write_text('model_provider = "custom"\n', encoding="utf-8")
    recovery.configure_paths(codex_home)
    assert recovery.run_recovery("test") == 3
    status = json.loads(recovery.STATUS_FILE.read_text(encoding="utf-8"))
    assert status["status"] == "model_provider_not_found"
    assert status["active_model_provider"] == "custom"


def test_blocked_unindexed_session_is_not_reconstructed(tmp_path):
    codex_home = tmp_path / ".codex"
    session_id = "00000000-0000-0000-0000-000000000001"
    rollout = codex_home / "sessions" / f"rollout-2026-01-01-{session_id}.jsonl"
    rollout.parent.mkdir(parents=True)
    write_rollout(rollout, [{"type": "message", "id": "item_unknown", "content": []}])
    database = sqlite3.connect(codex_home / "state_5.sqlite")
    database.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, model_provider TEXT, rollout_path TEXT, archived INTEGER)")
    database.commit()
    database.close()
    recovery.configure_paths(codex_home)
    assert recovery.run_recovery("test") == 2
    database = sqlite3.connect(codex_home / "state_5.sqlite")
    try:
        assert database.execute("SELECT COUNT(*) FROM threads").fetchone()[0] == 0
    finally:
        database.close()


def test_same_custom_provider_history_is_byte_identical(tmp_path):
    rollout = tmp_path / "rollout-test.jsonl"
    write_rollout(rollout, [
        {"type": "message", "id": "resp_native_msg", "content": []},
        {"type": "function_call", "id": "ctc_native", "name": "tool", "call_id": "native"},
    ], provider="custom")
    before = rollout.read_bytes()
    report = recovery.audit_provider_history(rollout, "custom")
    assert report["status"] == "compatible"
    assert not report["rewrite_required"]
    assert rollout.read_bytes() == before


def test_openai_to_declared_custom_direction_is_blocked(tmp_path):
    rollout = tmp_path / "rollout-test.jsonl"
    write_rollout(rollout, [{"type": "message", "id": "msg_native", "content": []}], provider="openai")
    report = recovery.audit_provider_history(rollout, "custom")
    assert report["status"] == "blocked"
    assert "unsupported_provider_migration:openai->custom" in report["blockers"]

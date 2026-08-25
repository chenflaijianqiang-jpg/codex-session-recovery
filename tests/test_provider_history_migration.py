import json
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

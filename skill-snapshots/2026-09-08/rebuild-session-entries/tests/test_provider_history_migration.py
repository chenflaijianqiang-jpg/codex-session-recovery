import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "rebuild_session_entries.py"
)
SPEC = importlib.util.spec_from_file_location("rebuild_session_entries", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def write_rollout(path, payloads, provider="custom"):
    rows = [
        {
            "timestamp": "2026-08-13T00:00:00Z",
            "type": "session_meta",
            "payload": {"id": "test-session", "model_provider": provider},
        }
    ]
    rows.extend(
        {
            "timestamp": "2026-08-13T00:00:01Z",
            "type": "response_item",
            "payload": payload,
        }
        for payload in payloads
    )
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def response_payloads(path):
    return [
        row["payload"]
        for row in (
            json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
        )
        if row.get("type") == "response_item"
    ]


class ProviderHistoryMigrationTests(unittest.TestCase):
    def test_collect_session_files_uses_session_meta_id_not_appended_filename_id(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            codex_root = Path(temp_dir) / ".codex"
            session_dir = codex_root / "sessions" / "2026" / "08" / "25"
            session_dir.mkdir(parents=True)
            real_id = "11111111-2222-4333-8444-555555555555"
            ghost_id = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
            canonical = session_dir / "rollout-2026-08-25T18-51-21-{}.jsonl".format(real_id)
            appended = session_dir / "rollout-2026-08-25T18-57-58-{}_{}.jsonl".format(
                real_id,
                ghost_id,
            )
            row = {
                "timestamp": "2026-08-25T18:51:21Z",
                "type": "session_meta",
                "payload": {"id": real_id, "model_provider": "openai"},
            }
            content = json.dumps(row) + "\n"
            canonical.write_text(content, encoding="utf-8")
            appended.write_text(
                content
                + json.dumps(
                    {
                        "timestamp": "2026-08-25T18:57:59Z",
                        "type": "response_item",
                        "payload": {
                            "type": "message",
                            "id": "msg_richer",
                            "role": "assistant",
                            "content": [{"type": "output_text", "text": "richer history"}],
                        },
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            old_codex_dir = MODULE.CODEX_DIR
            MODULE.CODEX_DIR = codex_root
            try:
                session_files, duplicates = MODULE.collect_session_files()
            finally:
                MODULE.CODEX_DIR = old_codex_dir

            self.assertEqual(set(session_files), {real_id})
            self.assertNotIn(ghost_id, session_files)
            self.assertEqual(len(duplicates[real_id]), 2)
            self.assertEqual(session_files[real_id], appended)

            aliases = MODULE.duplicate_thread_aliases(
                {
                    real_id: {"rollout_path": str(appended)},
                    ghost_id: {"rollout_path": str(appended)},
                }
            )
            self.assertEqual(
                aliases,
                [
                    {
                        "thread_id": ghost_id,
                        "canonical_session_id": real_id,
                        "rollout_path": str(appended),
                    }
                ],
            )

    def test_available_alternate_provider_history_is_preserved(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            rollout = root / "rollout-test-session.jsonl"
            external_root = root / "external-backup"
            external_root.mkdir()
            storage_file = root / "storage.json"
            storage_file.write_text(
                json.dumps(
                    {
                        "primary_backup_root": str(external_root),
                        "provider_history_backup_retention": 1,
                    }
                ),
                encoding="utf-8",
            )
            write_rollout(
                rollout,
                [
                    {
                        "type": "message",
                        "id": "resp_vendor_native_msg",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "keep vendor history"}],
                    }
                ],
                provider="vendor",
            )
            before = rollout.read_bytes()
            old_storage_file = MODULE.STORAGE_FILE
            MODULE.STORAGE_FILE = storage_file
            result = {}
            try:
                reports = MODULE.migrate_provider_histories(
                    {"test-session": rollout},
                    "openai",
                    {"openai", "vendor"},
                    result,
                )
            finally:
                MODULE.STORAGE_FILE = old_storage_file

            self.assertEqual(rollout.read_bytes(), before)
            self.assertEqual(reports["test-session"]["target_provider"], "vendor")
            self.assertTrue(reports["test-session"]["provider_binding_preserved"])
            self.assertEqual(result["provider_history_migrated_count"], 0)
            self.assertEqual(result["provider_history_backup_dir"], "")

    def test_database_rebind_candidates_exclude_available_alternate_provider(self):
        existing_rows = {
            "keep-vendor": {"model_provider": "vendor"},
            "keep-openai": {"model_provider": "openai"},
            "rebind-missing": {"model_provider": "missing-provider"},
        }
        reports = {
            session_id: {"status": "compatible"}
            for session_id in existing_rows
        }

        candidates = MODULE.provider_rebind_candidates(
            existing_rows,
            "openai",
            {"openai", "vendor"},
            set(),
            reports,
        )

        self.assertEqual(candidates, [("rebind-missing", "openai")])

    def test_resp_message_ids_are_migrated_to_msg_ids(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            rollout = Path(temp_dir) / "rollout-test-session.jsonl"
            write_rollout(
                rollout,
                [
                    {
                        "type": "message",
                        "id": "resp_abc123_msg",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "保留正文"}],
                    }
                ],
            )

            report = MODULE.audit_provider_history(rollout, "openai")

            self.assertEqual(report["status"], "migratable")
            self.assertEqual(report["message_ids_to_normalize"], 1)
            MODULE.rewrite_provider_history(rollout, report)
            payload = response_payloads(rollout)[0]
            self.assertEqual(payload["id"], "msg_abc123")
            self.assertEqual(payload["content"][0]["text"], "保留正文")

    def test_failed_empty_tool_call_and_unsupported_output_are_removed_as_pair(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            rollout = Path(temp_dir) / "rollout-test-session.jsonl"
            write_rollout(
                rollout,
                [
                    {
                        "type": "function_call",
                        "id": "fc_call_bad",
                        "name": "",
                        "arguments": "{}",
                        "call_id": "call_bad",
                    },
                    {
                        "type": "function_call_output",
                        "id": "fco_bad",
                        "call_id": "call_bad",
                        "output": "unsupported call: ",
                    },
                    {
                        "type": "message",
                        "id": "resp_after_msg",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "仍然保留"}],
                    },
                ],
            )

            report = MODULE.audit_provider_history(rollout, "openai")

            self.assertEqual(report["status"], "migratable")
            self.assertEqual(report["failed_tool_pairs_to_remove"], 1)
            MODULE.rewrite_provider_history(rollout, report)
            payloads = response_payloads(rollout)
            self.assertEqual([item["type"] for item in payloads], ["message"])
            self.assertEqual(payloads[0]["content"][0]["text"], "仍然保留")

    def test_empty_tool_call_with_meaningful_output_blocks_migration(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            rollout = Path(temp_dir) / "rollout-test-session.jsonl"
            write_rollout(
                rollout,
                [
                    {
                        "type": "function_call",
                        "id": "fc_call_unknown",
                        "name": "",
                        "arguments": "{}",
                        "call_id": "call_unknown",
                    },
                    {
                        "type": "function_call_output",
                        "id": "fco_unknown",
                        "call_id": "call_unknown",
                        "output": "valuable result that must not be discarded",
                    },
                ],
            )

            report = MODULE.audit_provider_history(rollout, "openai")

            self.assertEqual(report["status"], "blocked")
            self.assertIn("empty_function_name", report["blockers"])

    def test_native_openai_history_is_unchanged(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            rollout = Path(temp_dir) / "rollout-test-session.jsonl"
            write_rollout(
                rollout,
                [
                    {
                        "type": "message",
                        "id": "msg_native",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "ok"}],
                    },
                    {
                        "type": "function_call",
                        "id": "fc_native",
                        "name": "exec_command",
                        "arguments": "{}",
                        "call_id": "call_native",
                    },
                ],
                provider="openai",
            )
            before = rollout.read_bytes()

            report = MODULE.audit_provider_history(rollout, "openai")

            self.assertEqual(report["status"], "compatible")
            self.assertFalse(report["rewrite_required"])
            self.assertEqual(rollout.read_bytes(), before)

    def test_compatible_custom_history_rewrites_provider_metadata(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            rollout = Path(temp_dir) / "rollout-test-session.jsonl"
            write_rollout(
                rollout,
                [
                    {
                        "type": "message",
                        "id": "msg_native",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "ok"}],
                    }
                ],
                provider="custom",
            )

            report = MODULE.audit_provider_history(rollout, "openai")

            self.assertEqual(report["status"], "migratable")
            self.assertEqual(report["provider_metadata_to_update"], 1)
            MODULE.rewrite_provider_history(rollout, report)
            verification = MODULE.audit_provider_history(rollout, "openai")
            self.assertEqual(verification["source_provider"], "openai")
            self.assertEqual(verification["status"], "compatible")
            self.assertFalse(verification["rewrite_required"])

    def test_known_resp_ids_are_repaired_even_if_metadata_already_says_openai(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            rollout = Path(temp_dir) / "rollout-test-session.jsonl"
            write_rollout(
                rollout,
                [
                    {
                        "type": "message",
                        "id": "resp_already_rebound_msg",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "ok"}],
                    }
                ],
                provider="openai",
            )

            report = MODULE.audit_provider_history(rollout, "openai")

            self.assertEqual(report["status"], "migratable")
            self.assertTrue(report["rewrite_required"])

    def test_batch_migration_creates_backup_manifest_before_rewrite(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            rollout = root / "rollout-test-session.jsonl"
            recovery_dir = root / "session-recovery"
            recovery_dir.mkdir()
            external_root = root / "external-backup"
            external_root.mkdir()
            storage_file = recovery_dir / "storage.json"
            storage_file.write_text(
                json.dumps({"primary_backup_root": str(external_root)}),
                encoding="utf-8",
            )
            write_rollout(
                rollout,
                [
                    {
                        "type": "message",
                        "id": "resp_backup_msg",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "ok"}],
                    }
                ],
            )
            old_recovery_dir = MODULE.RECOVERY_DIR
            old_storage_file = getattr(MODULE, "STORAGE_FILE", None)
            MODULE.RECOVERY_DIR = recovery_dir
            MODULE.STORAGE_FILE = storage_file
            result = {}
            try:
                MODULE.migrate_provider_histories(
                    {"test-session": rollout}, "openai", result
                )
            finally:
                MODULE.RECOVERY_DIR = old_recovery_dir
                if old_storage_file is None:
                    del MODULE.STORAGE_FILE
                else:
                    MODULE.STORAGE_FILE = old_storage_file

            self.assertEqual(result["provider_history_migrated"], ["test-session"])
            backup_dir = Path(result["provider_history_backup_dir"])
            manifest = json.loads(
                (backup_dir / "manifest.json").read_text(encoding="utf-8")
            )
            backup = Path(manifest["files"][0]["backup_path"])
            self.assertIn("resp_backup_msg", backup.read_text(encoding="utf-8"))
            self.assertIn("msg_backup", rollout.read_text(encoding="utf-8"))

    def test_successful_batch_migration_keeps_only_latest_configured_backup(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            rollout = root / "rollout-test-session.jsonl"
            external_root = root / "external-backup"
            backup_root = external_root / "provider-history-migrations"
            backup_root.mkdir(parents=True)
            old_one = backup_root / "pre-provider-history-migration-20260101-000000"
            old_two = backup_root / "pre-provider-history-migration-20260201-000000"
            unrelated = backup_root / "keep-unrelated-directory"
            old_one.mkdir()
            old_two.mkdir()
            unrelated.mkdir()
            (old_one / "manifest.json").write_text("{}\n", encoding="utf-8")
            (old_two / "manifest.json").write_text("{}\n", encoding="utf-8")
            storage_file = root / "storage.json"
            storage_file.write_text(
                json.dumps(
                    {
                        "primary_backup_root": str(external_root),
                        "provider_history_backup_retention": 1,
                    }
                ),
                encoding="utf-8",
            )
            write_rollout(
                rollout,
                [
                    {
                        "type": "message",
                        "id": "resp_retention_msg",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "ok"}],
                    }
                ],
            )
            old_storage_file = MODULE.STORAGE_FILE
            MODULE.STORAGE_FILE = storage_file
            result = {}
            try:
                MODULE.migrate_provider_histories(
                    {"test-session": rollout}, "openai", {"openai"}, result
                )
            finally:
                MODULE.STORAGE_FILE = old_storage_file

            retained = sorted(
                path
                for path in backup_root.iterdir()
                if path.name.startswith("pre-provider-history-migration-")
            )
            self.assertEqual(retained, [Path(result["provider_history_backup_dir"])])
            self.assertEqual(result["provider_history_backups_pruned_count"], 2)
            self.assertTrue(unrelated.is_dir())

    def test_batch_migration_uses_configured_external_backup_root(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            rollout = root / "rollout-test-session.jsonl"
            recovery_dir = root / "session-recovery"
            recovery_dir.mkdir()
            external_root = root / "external-backup"
            external_root.mkdir()
            storage_file = recovery_dir / "storage.json"
            storage_file.write_text(
                json.dumps({"primary_backup_root": str(external_root)}),
                encoding="utf-8",
            )
            write_rollout(
                rollout,
                [
                    {
                        "type": "message",
                        "id": "resp_external_backup_msg",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "ok"}],
                    }
                ],
            )
            old_recovery_dir = MODULE.RECOVERY_DIR
            old_storage_file = getattr(MODULE, "STORAGE_FILE", None)
            MODULE.RECOVERY_DIR = recovery_dir
            MODULE.STORAGE_FILE = storage_file
            result = {}
            try:
                MODULE.migrate_provider_histories(
                    {"test-session": rollout}, "openai", result
                )
            finally:
                MODULE.RECOVERY_DIR = old_recovery_dir
                if old_storage_file is None:
                    del MODULE.STORAGE_FILE
                else:
                    MODULE.STORAGE_FILE = old_storage_file

            backup_dir = Path(result["provider_history_backup_dir"])
            self.assertEqual(
                backup_dir.parent,
                external_root / "provider-history-migrations",
            )
            self.assertTrue((backup_dir / "manifest.json").is_file())
            self.assertEqual(
                list(recovery_dir.glob("pre-provider-history-migration-*")),
                [],
            )

    def test_batch_migration_stops_when_external_backup_root_is_unavailable(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            rollout = root / "rollout-test-session.jsonl"
            recovery_dir = root / "session-recovery"
            recovery_dir.mkdir()
            unavailable_root = root / "unmounted-external-drive"
            storage_file = recovery_dir / "storage.json"
            storage_file.write_text(
                json.dumps({"primary_backup_root": str(unavailable_root)}),
                encoding="utf-8",
            )
            write_rollout(
                rollout,
                [
                    {
                        "type": "message",
                        "id": "resp_must_not_rewrite_msg",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "keep"}],
                    }
                ],
            )
            before = rollout.read_bytes()
            old_recovery_dir = MODULE.RECOVERY_DIR
            old_storage_file = MODULE.STORAGE_FILE
            MODULE.RECOVERY_DIR = recovery_dir
            MODULE.STORAGE_FILE = storage_file
            try:
                with self.assertRaisesRegex(RuntimeError, "external.*unavailable"):
                    MODULE.migrate_provider_histories(
                        {"test-session": rollout}, "openai", {}
                    )
            finally:
                MODULE.RECOVERY_DIR = old_recovery_dir
                MODULE.STORAGE_FILE = old_storage_file

            self.assertEqual(rollout.read_bytes(), before)
            self.assertFalse(unavailable_root.exists())
            self.assertEqual(
                list(recovery_dir.glob("pre-provider-history-migration-*")),
                [],
            )

    def test_unknown_custom_message_id_blocks_instead_of_guessing(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            rollout = Path(temp_dir) / "rollout-test-session.jsonl"
            write_rollout(
                rollout,
                [
                    {
                        "type": "message",
                        "id": "item_legacy",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "unknown"}],
                    }
                ],
            )

            report = MODULE.audit_provider_history(rollout, "openai")

            self.assertEqual(report["status"], "blocked")
            self.assertIn("unsupported_message_id:item_legacy", report["blockers"])


if __name__ == "__main__":
    unittest.main()

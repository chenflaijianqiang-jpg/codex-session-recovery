from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest


SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "rebuild_session_entries.py"
)
class MappingOnlyModeTests(unittest.TestCase):
    def test_mapping_only_removes_db_alias_but_keeps_rollout_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            codex_root = Path(temp_dir) / ".codex"
            session_dir = codex_root / "sessions" / "2026" / "08" / "25"
            recovery_dir = codex_root / "session-recovery"
            session_dir.mkdir(parents=True)
            recovery_dir.mkdir(parents=True)
            canonical_id = "11111111-2222-4333-8444-555555555555"
            alias_id = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
            rollout = session_dir / (
                "rollout-2026-08-25T18-57-58-{}_{}.jsonl".format(
                    canonical_id,
                    alias_id,
                )
            )
            rollout.write_text(
                json.dumps(
                    {
                        "timestamp": "2026-08-25T18:57:58Z",
                        "type": "session_meta",
                        "payload": {
                            "id": canonical_id,
                            "cwd": temp_dir,
                            "source": "vscode",
                            "model_provider": "openai",
                            "thread_source": "user",
                        },
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            with closing(sqlite3.connect(codex_root / "state_5.sqlite")) as connection:
                connection.execute(
                    """
                    CREATE TABLE threads (
                        id TEXT PRIMARY KEY,
                        rollout_path TEXT NOT NULL,
                        model_provider TEXT NOT NULL,
                        cwd TEXT NOT NULL,
                        archived INTEGER NOT NULL DEFAULT 0,
                        agent_path TEXT,
                        thread_source TEXT,
                        created_at_ms INTEGER,
                        updated_at_ms INTEGER,
                        recency_at_ms INTEGER
                    )
                    """
                )
                for thread_id in (canonical_id, alias_id):
                    connection.execute(
                        """
                        INSERT INTO threads (
                            id, rollout_path, model_provider, cwd, archived,
                            agent_path, thread_source, created_at_ms,
                            updated_at_ms, recency_at_ms
                        ) VALUES (?, ?, 'openai', ?, 0, NULL, 'user', 1, 1, 1)
                        """,
                        (thread_id, str(rollout), temp_dir),
                    )
                connection.commit()
            (codex_root / "config.toml").write_text(
                'model_provider = "openai"\n',
                encoding="utf-8",
            )
            (codex_root / ".codex-global-state.json").write_text(
                json.dumps(
                    {
                        "local-projects": {},
                        "thread-project-assignments": {},
                        "projectless-thread-ids": [],
                        "sidebar-project-thread-orders": {},
                    }
                ),
                encoding="utf-8",
            )

            completed = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--reason",
                    "test-alias",
                    "--mode",
                    "mapping-only",
                ],
                env={
                    **os.environ,
                    "CODEX_SESSION_RECOVERY_TEST_ROOT": str(codex_root),
                },
                capture_output=True,
                text=True,
                timeout=30,
            )

            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertTrue(rollout.is_file())
            with closing(sqlite3.connect(codex_root / "state_5.sqlite")) as connection:
                ids = {
                    row[0]
                    for row in connection.execute("SELECT id FROM threads")
                }
            self.assertEqual(ids, {canonical_id})
            status = json.loads(
                (recovery_dir / "latest-lite.json").read_text(encoding="utf-8")
            )
            self.assertEqual(status["removed_duplicate_thread_rows"], [alias_id])
            self.assertEqual(status["removed_duplicate_thread_row_count"], 1)

    def test_default_cli_keeps_the_original_full_mode(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            codex_root = Path(temp_dir) / ".codex"
            completed = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--reason",
                    "test-full-default",
                ],
                env={
                    **os.environ,
                    "CODEX_SESSION_RECOVERY_TEST_ROOT": str(codex_root),
                },
                capture_output=True,
                text=True,
                timeout=30,
            )

            self.assertEqual(completed.returncode, 3, completed.stderr)
            full_status = codex_root / "session-recovery" / "latest.json"
            lite_status = codex_root / "session-recovery" / "latest-lite.json"
            self.assertEqual(
                json.loads(full_status.read_text(encoding="utf-8"))["mode"],
                "full",
            )
            self.assertFalse(lite_status.exists())

    def test_repairs_local_mappings_without_provider_changes_or_backups(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            codex_root = Path(temp_dir) / ".codex"
            project_root = Path(temp_dir) / "project"
            session_dir = codex_root / "sessions" / "2026" / "08" / "25"
            recovery_dir = codex_root / "session-recovery"
            project_root.mkdir(parents=True)
            session_dir.mkdir(parents=True)
            recovery_dir.mkdir(parents=True)

            sentinel_id = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
            with closing(sqlite3.connect(codex_root / "state_5.sqlite")) as connection:
                connection.execute(
                    """
                    CREATE TABLE threads (
                        id TEXT PRIMARY KEY,
                        rollout_path TEXT NOT NULL,
                        model_provider TEXT NOT NULL,
                        cwd TEXT NOT NULL,
                        archived INTEGER NOT NULL DEFAULT 0,
                        agent_path TEXT,
                        thread_source TEXT,
                        created_at_ms INTEGER,
                        updated_at_ms INTEGER,
                        recency_at_ms INTEGER
                    )
                    """
                )
                connection.execute(
                    """
                    INSERT INTO threads (
                        id, rollout_path, model_provider, cwd, archived,
                        agent_path, thread_source, created_at_ms,
                        updated_at_ms, recency_at_ms
                    ) VALUES (?, ?, ?, ?, 0, NULL, 'user', 1, 1, 1)
                    """,
                    (
                        sentinel_id,
                        str(codex_root / "sessions" / "sentinel.jsonl"),
                        "provider-must-stay",
                        str(Path(temp_dir) / "sentinel-project"),
                    ),
                )
                connection.commit()

            session_id = "11111111-2222-4333-8444-555555555555"
            rollout = session_dir / f"rollout-2026-08-25T00-00-00-{session_id}.jsonl"
            rollout_rows = [
                {
                    "timestamp": "2026-08-25T00:00:00Z",
                    "type": "session_meta",
                    "payload": {
                        "id": session_id,
                        "timestamp": "2026-08-25T00:00:00Z",
                        "cwd": str(project_root),
                        "source": "vscode",
                        "model_provider": "legacy-provider",
                        "thread_source": "user",
                    },
                },
                {
                    "timestamp": "2026-08-25T00:00:01Z",
                    "type": "response_item",
                    "payload": {
                        "type": "message",
                        "id": "resp_provider_specific_msg",
                        "role": "user",
                        "content": [
                            {"type": "input_text", "text": "Lite mapping test"}
                        ],
                    },
                },
            ]
            rollout.write_text(
                "".join(json.dumps(row) + "\n" for row in rollout_rows),
                encoding="utf-8",
            )
            rollout_before = rollout.read_bytes()

            (codex_root / "config.toml").write_text(
                'model_provider = "openai"\n',
                encoding="utf-8",
            )
            global_state = {
                "local-projects": {
                    "project-lite": {
                        "rootPaths": [str(project_root)],
                    }
                },
                "thread-project-assignments": {},
                "projectless-thread-ids": [session_id],
                "sidebar-project-thread-orders": {},
            }
            (codex_root / ".codex-global-state.json").write_text(
                json.dumps(global_state),
                encoding="utf-8",
            )

            completed = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--reason",
                    "test",
                    "--mode",
                    "mapping-only",
                ],
                env={
                    **os.environ,
                    "CODEX_SESSION_RECOVERY_TEST_ROOT": str(codex_root),
                },
                capture_output=True,
                text=True,
                timeout=30,
            )

            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(rollout.read_bytes(), rollout_before)
            with closing(sqlite3.connect(codex_root / "state_5.sqlite")) as connection:
                self.assertEqual(
                    connection.execute(
                        "SELECT model_provider FROM threads WHERE id=?",
                        (sentinel_id,),
                    ).fetchone()[0],
                    "provider-must-stay",
                )
                restored = connection.execute(
                    "SELECT rollout_path, cwd FROM threads WHERE id=?",
                    (session_id,),
                ).fetchone()
                self.assertEqual(restored, (str(rollout), str(project_root)))

            state_after = json.loads(
                (codex_root / ".codex-global-state.json").read_text(encoding="utf-8")
            )
            self.assertEqual(
                state_after["thread-project-assignments"][session_id]["projectId"],
                "project-lite",
            )
            self.assertIn(
                session_id,
                state_after["sidebar-project-thread-orders"]["project-lite"]["threadIds"],
            )

            status = json.loads(
                (recovery_dir / "latest-lite.json").read_text(encoding="utf-8")
            )
            self.assertEqual(status["mode"], "mapping-only")
            self.assertEqual(status["status"], "ok")
            self.assertEqual(status["provider_rebinding_count"], 0)
            self.assertEqual(status["provider_history_audited_count"], 0)
            self.assertFalse(status["restart_required"])

            generated_names = {path.name for path in recovery_dir.iterdir()}
            self.assertEqual(
                generated_names,
                {"latest-lite.json", "recovery-lite.log.jsonl", "recovery-lite.lock"},
            )


if __name__ == "__main__":
    unittest.main()

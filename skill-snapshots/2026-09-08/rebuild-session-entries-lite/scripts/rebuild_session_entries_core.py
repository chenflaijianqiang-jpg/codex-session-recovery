#!/usr/bin/env python3
"""Audit and repair Codex session-file to thread-index links."""

import argparse
from contextlib import contextmanager
import datetime as dt
import json
import os
from pathlib import Path
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None

try:
    import msvcrt
except ImportError:
    msvcrt = None


CODEX_DIR = Path(
    os.environ.get("CODEX_SESSION_RECOVERY_TEST_ROOT")
    or os.environ.get("CODEX_HOME")
    or (Path.home() / ".codex")
).expanduser()
STATE_DB = CODEX_DIR / "state_5.sqlite"
RECOVERY_DIR = CODEX_DIR / "session-recovery"
SNAPSHOT_DB = RECOVERY_DIR / "known-good-state.sqlite"
STATUS_FILE = RECOVERY_DIR / "latest.json"
LOG_FILE = RECOVERY_DIR / "recovery.log.jsonl"
LOCK_FILE = RECOVERY_DIR / "recovery.lock"
LITE_STATUS_FILE = RECOVERY_DIR / "latest-lite.json"
LITE_LOG_FILE = RECOVERY_DIR / "recovery-lite.log.jsonl"
LITE_LOCK_FILE = RECOVERY_DIR / "recovery-lite.lock"
CONFIG_FILE = CODEX_DIR / "config.toml"
GLOBAL_STATE_FILE = CODEX_DIR / ".codex-global-state.json"
PROJECT_RELOCATIONS_FILE = RECOVERY_DIR / "project-relocations.json"
STORAGE_FILE = RECOVERY_DIR / "storage.json"
UUID_RE = re.compile(
    r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl$"
)
UUID_VALUE_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
CUSTOM_RESPONSE_MESSAGE_RE = re.compile(r"^resp_(.+)_msg$")


def utc_now():
    return dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def is_relative_to(path, parent):
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except (OSError, ValueError):
        return False


def atomic_json_write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def append_log(payload, log_file=LOG_FILE):
    with log_file.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")


def notify(message):
    if platform.system() != "Darwin":
        return
    try:
        subprocess.run(
            [
                "/usr/bin/osascript",
                "-e",
                'display notification "{}" with title "Codex 会话恢复"'.format(
                    message.replace("\\", "\\\\").replace('"', '\\"')
                ),
            ],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
    except Exception:
        pass


def rollout_session_id(path):
    """Prefer the authoritative session_meta ID over a potentially altered filename."""
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if row.get("type") != "session_meta":
                    continue
                payload = row.get("payload")
                session_id = payload.get("id") if isinstance(payload, dict) else None
                if isinstance(session_id, str) and UUID_VALUE_RE.fullmatch(session_id):
                    return session_id
                break
    except OSError:
        pass
    match = UUID_RE.search(path.name)
    return match.group(1) if match else None


def session_file_priority(path):
    """Prefer active and richer duplicate rollouts without deleting either copy."""
    try:
        stat = path.stat()
        size = stat.st_size
        modified = stat.st_mtime
    except OSError:
        size = 0
        modified = 0
    return (
        1 if is_relative_to(path, CODEX_DIR / "sessions") else 0,
        size,
        modified,
        str(path),
    )


def collect_session_files():
    candidates = []
    for base in (CODEX_DIR / "sessions", CODEX_DIR / "archived_sessions"):
        if base.exists():
            candidates.extend(base.rglob("rollout-*.jsonl"))

    by_id = {}
    duplicates = {}
    for path in sorted(candidates):
        session_id = rollout_session_id(path)
        if not session_id:
            continue
        previous = by_id.get(session_id)
        if previous is None:
            by_id[session_id] = path
            continue
        duplicates.setdefault(session_id, [str(previous)]).append(str(path))
        if session_file_priority(path) > session_file_priority(previous):
            by_id[session_id] = path
    return by_id, duplicates


def duplicate_thread_aliases(existing_rows):
    """Find DB-only aliases that point at another existing thread's rollout."""
    aliases = []
    existing_ids = set(existing_rows)
    for thread_id, row in existing_rows.items():
        rollout_path = row.get("rollout_path")
        if not isinstance(rollout_path, str) or not rollout_path:
            continue
        path = Path(rollout_path)
        if not path.is_file():
            continue
        canonical_id = rollout_session_id(path)
        if canonical_id and canonical_id != thread_id and canonical_id in existing_ids:
            aliases.append(
                {
                    "thread_id": thread_id,
                    "canonical_session_id": canonical_id,
                    "rollout_path": rollout_path,
                }
            )
    return sorted(aliases, key=lambda item: item["thread_id"])


def provider_configuration():
    """Return the active provider and providers declared in the current config."""
    active = "openai"
    available = {"openai"}
    if not CONFIG_FILE.exists():
        return active, available
    try:
        for raw_line in CONFIG_FILE.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            section = re.match(r'^\[model_providers\."?([^\]"]+)"?\]$', line)
            if section:
                available.add(section.group(1))
            if line.startswith("["):
                continue
            setting = re.match(r'^model_provider\s*=\s*"([^"]+)"', line)
            if setting:
                active = setting.group(1)
                available.add(active)
    except OSError:
        pass
    return active, available


def audit_provider_history(path, active_provider):
    """Classify whether a rollout can safely move to the active provider.

    The previous implementation only changed ``threads.model_provider``.  This
    audit keeps provider-specific response items from being submitted to a
    provider whose input schema rejects them.
    """
    source_provider = None
    message_rewrites = {}
    function_id_rewrites = {}
    provider_metadata_rewrites = {}
    empty_calls = {}
    outputs = {}
    blockers = []

    try:
        with path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle):
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                payload = row.get("payload")
                if row.get("type") == "session_meta" and isinstance(payload, dict):
                    if source_provider is None:
                        source_provider = payload.get("model_provider") or "openai"
                    recorded_provider = payload.get("model_provider")
                    if (
                        isinstance(recorded_provider, str)
                        and recorded_provider
                        and recorded_provider != active_provider
                    ):
                        provider_metadata_rewrites[line_number] = active_provider
                    continue
                if row.get("type") != "response_item" or not isinstance(payload, dict):
                    continue

                item_type = payload.get("type")
                if item_type == "function_call_output":
                    call_id = payload.get("call_id")
                    if isinstance(call_id, str) and call_id:
                        outputs[call_id] = (line_number, payload.get("output"))
                elif item_type == "function_call" and (
                    not isinstance(payload.get("name"), str)
                    or not payload.get("name").strip()
                ):
                    call_id = payload.get("call_id")
                    if isinstance(call_id, str) and call_id:
                        empty_calls[call_id] = line_number
                    else:
                        blockers.append("empty_function_name")

        source_provider = source_provider or "openai"
        provider_switch = source_provider != active_provider

        drop_lines = set()
        for call_id, call_line in empty_calls.items():
            output_entry = outputs.get(call_id)
            output_value = output_entry[1] if output_entry else None
            if (
                output_entry is not None
                and isinstance(output_value, str)
                and output_value.strip().startswith("unsupported call:")
            ):
                drop_lines.add(call_line)
                drop_lines.add(output_entry[0])
            else:
                blockers.append("empty_function_name")

        existing_ids = set()
        with path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle):
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                payload = row.get("payload")
                if row.get("type") != "response_item" or not isinstance(payload, dict):
                    continue
                item_id = payload.get("id")
                if isinstance(item_id, str) and item_id:
                    existing_ids.add(item_id)
                if line_number in drop_lines:
                    continue

                item_type = payload.get("type")
                if item_type == "message":
                    if not isinstance(item_id, str) or not item_id:
                        continue
                    match = CUSTOM_RESPONSE_MESSAGE_RE.match(item_id)
                    if match:
                        new_id = "msg_{}".format(match.group(1))
                        if new_id in existing_ids and new_id != item_id:
                            blockers.append("message_id_collision:{}".format(item_id))
                        else:
                            message_rewrites[line_number] = new_id
                    elif item_id.startswith("msg_"):
                        continue
                    elif provider_switch:
                        blockers.append("unsupported_message_id:{}".format(item_id))
                elif item_type == "function_call" and isinstance(item_id, str):
                    if item_id.startswith("ctc_"):
                        function_id_rewrites[line_number] = "fc_{}".format(item_id[4:])

    except OSError as error:
        blockers.append("rollout_read_error:{}".format(error))

    blockers = sorted(set(blockers))
    rewrite_required = bool(
        provider_metadata_rewrites
        or message_rewrites
        or function_id_rewrites
        or drop_lines
    )
    status = "blocked" if blockers else ("migratable" if rewrite_required else "compatible")
    return {
        "path": str(path),
        "source_provider": source_provider or "unknown",
        "target_provider": active_provider,
        "status": status,
        "rewrite_required": rewrite_required,
        "provider_metadata_to_update": len(provider_metadata_rewrites),
        "message_ids_to_normalize": len(message_rewrites),
        "function_ids_to_normalize": len(function_id_rewrites),
        "failed_tool_pairs_to_remove": len(drop_lines) // 2,
        "blockers": blockers,
        "_message_rewrites": message_rewrites,
        "_function_id_rewrites": function_id_rewrites,
        "_provider_metadata_rewrites": provider_metadata_rewrites,
        "_drop_line_numbers": sorted(drop_lines),
    }


def rewrite_provider_history(path, report):
    """Atomically apply a previously audited provider-history migration."""
    if report.get("status") == "blocked":
        raise ValueError("refusing to rewrite blocked provider history")
    if not report.get("rewrite_required"):
        return

    message_rewrites = report.get("_message_rewrites") or {}
    function_id_rewrites = report.get("_function_id_rewrites") or {}
    provider_metadata_rewrites = report.get("_provider_metadata_rewrites") or {}
    drop_lines = set(report.get("_drop_line_numbers") or [])
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with path.open("r", encoding="utf-8") as source, os.fdopen(
            fd, "w", encoding="utf-8"
        ) as target:
            for line_number, line in enumerate(source):
                if line_number in drop_lines:
                    continue
                if (
                    line_number not in provider_metadata_rewrites
                    and line_number not in message_rewrites
                    and line_number not in function_id_rewrites
                ):
                    target.write(line)
                    continue
                row = json.loads(line)
                if line_number in provider_metadata_rewrites:
                    row["payload"]["model_provider"] = provider_metadata_rewrites[line_number]
                if line_number in message_rewrites:
                    row["payload"]["id"] = message_rewrites[line_number]
                if line_number in function_id_rewrites:
                    row["payload"]["id"] = function_id_rewrites[line_number]
                target.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            target.flush()
            os.fsync(target.fileno())
        shutil.copymode(path, temp_name)
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def provider_history_storage():
    try:
        storage = json.loads(STORAGE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError("provider history backup storage is unavailable: {}".format(error))

    if not isinstance(storage, dict):
        raise RuntimeError("provider history backup storage must be a JSON object")
    return storage


def provider_history_backup_root(storage=None):
    storage = provider_history_storage() if storage is None else storage

    configured_root = storage.get("primary_backup_root")
    if not isinstance(configured_root, str) or not configured_root.strip():
        raise RuntimeError("primary_backup_root is missing from {}".format(STORAGE_FILE))

    external_root = Path(configured_root).expanduser()
    if not external_root.is_dir() or not os.access(str(external_root), os.W_OK):
        raise RuntimeError("external provider history backup root is unavailable: {}".format(external_root))

    backup_root = external_root / "provider-history-migrations"
    backup_root.mkdir(parents=True, exist_ok=True)
    return backup_root


def provider_history_backup_retention(storage=None):
    storage = provider_history_storage() if storage is None else storage
    retention = storage.get("provider_history_backup_retention", 0)
    if isinstance(retention, bool) or not isinstance(retention, int) or retention < 0:
        raise RuntimeError("provider_history_backup_retention must be a non-negative integer")
    return retention


def prune_provider_history_backups(backup_root, keep_dir, retention):
    """Delete only older migration-backup directories after a verified migration."""
    if retention <= 0:
        return []

    backup_root = backup_root.resolve()
    keep_dir = keep_dir.resolve()
    candidates = sorted(
        (
            path
            for path in backup_root.iterdir()
            if path.name.startswith("pre-provider-history-migration-")
            and path.is_dir()
            and not path.is_symlink()
        ),
        key=lambda path: path.name,
        reverse=True,
    )
    ordered = [keep_dir] + [path.resolve() for path in candidates if path.resolve() != keep_dir]
    retained = set(ordered[:retention])
    pruned = []
    for path in ordered[retention:]:
        resolved = path.resolve()
        if (
            resolved.parent != backup_root
            or not resolved.name.startswith("pre-provider-history-migration-")
            or resolved in retained
            or not resolved.is_dir()
            or resolved.is_symlink()
        ):
            continue
        shutil.rmtree(resolved)
        pruned.append(str(resolved))
    return pruned


def preserved_provider_report(path, source_provider):
    """Describe an alternate provider history that must remain byte-for-byte intact."""
    return {
        "path": str(path),
        "source_provider": source_provider,
        "target_provider": source_provider,
        "status": "compatible",
        "rewrite_required": False,
        "provider_binding_preserved": True,
        "provider_metadata_to_update": 0,
        "message_ids_to_normalize": 0,
        "function_ids_to_normalize": 0,
        "failed_tool_pairs_to_remove": 0,
        "blockers": [],
        "_message_rewrites": {},
        "_function_id_rewrites": {},
        "_provider_metadata_rewrites": {},
        "_drop_line_numbers": [],
    }


def migrate_provider_histories(
    session_files,
    active_provider,
    available_providers,
    result=None,
):
    """Audit all rollouts and migrate only histories with deterministic fixes."""
    # Backward-compatible three-argument form used by older callers/tests.
    if result is None:
        result = available_providers
        available_providers = {active_provider}
    available_providers = set(available_providers)
    available_providers.add(active_provider)
    reports = {}
    migratable = []
    blocked = []
    preserved = []
    for session_id, path in session_files.items():
        report = audit_provider_history(path, active_provider)
        source_provider = report["source_provider"]
        if source_provider != active_provider and source_provider in available_providers:
            report = preserved_provider_report(path, source_provider)
            preserved.append(session_id)
        reports[session_id] = report
        if report["status"] == "migratable":
            migratable.append((session_id, path, report))
        elif report["status"] == "blocked":
            blocked.append(
                {
                    "session_id": session_id,
                    "rollout_path": str(path),
                    "source_provider": report["source_provider"],
                    "blockers": report["blockers"],
                }
            )

    migrated = []
    backup_dir = None
    backups_pruned = []
    if migratable:
        storage = provider_history_storage()
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_root = provider_history_backup_root(storage)
        backup_dir = backup_root / "pre-provider-history-migration-{}".format(stamp)
        backup_dir.mkdir(parents=True, exist_ok=False)
        manifest = {
            "created_at": utc_now(),
            "active_provider": active_provider,
            "files": [],
        }
        for session_id, path, report in migratable:
            backup_path = backup_dir / path.name
            shutil.copy2(path, backup_path)
            manifest["files"].append(
                {
                    "session_id": session_id,
                    "rollout_path": str(path),
                    "backup_path": str(backup_path),
                    "provider_metadata_updated": report["provider_metadata_to_update"],
                    "message_ids_normalized": report["message_ids_to_normalize"],
                    "function_ids_normalized": report["function_ids_to_normalize"],
                    "failed_tool_pairs_removed": report["failed_tool_pairs_to_remove"],
                }
            )
        atomic_json_write(backup_dir / "manifest.json", manifest)

        for session_id, path, report in migratable:
            try:
                rewrite_provider_history(path, report)
                verification = audit_provider_history(path, active_provider)
                if verification["status"] == "blocked" or verification["rewrite_required"]:
                    raise ValueError("post-migration provider history verification failed")
                migrated.append(session_id)
            except Exception as error:
                backup_path = backup_dir / path.name
                if backup_path.exists():
                    shutil.copy2(backup_path, path)
                blocked.append(
                    {
                        "session_id": session_id,
                        "rollout_path": str(path),
                        "source_provider": report["source_provider"],
                        "blockers": ["migration_error:{}: {}".format(type(error).__name__, error)],
                    }
                )

        if len(migrated) == len(migratable) and not blocked:
            retention = provider_history_backup_retention(storage)
            backups_pruned = prune_provider_history_backups(
                backup_root,
                backup_dir,
                retention,
            )

    result["provider_history_audited_count"] = len(reports)
    result["provider_bindings_preserved"] = sorted(preserved)
    result["provider_bindings_preserved_count"] = len(preserved)
    result["provider_history_migrated"] = migrated
    result["provider_history_migrated_count"] = len(migrated)
    result["provider_history_backup_dir"] = str(backup_dir) if backup_dir else ""
    result["provider_history_backups_pruned"] = backups_pruned
    result["provider_history_backups_pruned_count"] = len(backups_pruned)
    result["provider_migration_blocked"] = blocked
    result["provider_migration_blocked_count"] = len(blocked)
    return reports


def provider_rebind_candidates(
    existing_rows,
    active_provider,
    available_providers,
    blocked_provider_ids,
    history_reports,
):
    """Plan DB-only binding repairs without changing usable alternate providers."""
    candidates = []
    for session_id, row in existing_rows.items():
        current_provider = row.get("model_provider") or "openai"
        report = history_reports.get(session_id)
        if (
            current_provider in available_providers
            or session_id in blocked_provider_ids
            or not report
            or report.get("status") == "blocked"
        ):
            continue
        target_provider = report.get("target_provider") or active_provider
        if target_provider not in available_providers:
            target_provider = active_provider
        candidates.append((session_id, target_provider))
    return sorted(candidates)


def repair_relocated_project_paths(
    connection,
    result,
    create_backups=True,
    commit_changes=True,
):
    """Move saved project and thread paths to configured, mounted destinations."""
    result["project_relocation_status"] = "not_configured"
    result["project_relocation_rules_available"] = 0
    result["project_state_strings_updated"] = 0
    result["thread_cwds_updated"] = 0
    if not PROJECT_RELOCATIONS_FILE.exists() or not GLOBAL_STATE_FILE.exists():
        return

    try:
        config = json.loads(PROJECT_RELOCATIONS_FILE.read_text(encoding="utf-8"))
        state = json.loads(GLOBAL_STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        result["project_relocation_status"] = "config_error: {}".format(error)
        return

    relocations = []
    for item in config.get("relocations") or []:
        if not isinstance(item, dict):
            continue
        old = item.get("old")
        new = item.get("new")
        if isinstance(old, str) and old and isinstance(new, str) and Path(new).is_dir():
            relocations.append((old.rstrip("/"), new.rstrip("/")))
    relocations.sort(key=lambda pair: len(pair[0]), reverse=True)
    result["project_relocation_rules_available"] = len(relocations)
    if not relocations:
        result["project_relocation_status"] = "destination_unavailable"
        return

    state_change_count = 0

    def collapse_repeated_destination(value, destination):
        marker = "-已恢复"
        if not destination.endswith(marker):
            return value
        if value == destination or not value.startswith(destination + marker):
            return value
        suffix = value[len(destination):]
        while suffix.startswith(marker):
            suffix = suffix[len(marker):]
        return destination + suffix

    def replace_path_prefix(value, old, new):
        candidates = (old, old.replace("/", "\\"))
        for candidate in candidates:
            if value == candidate:
                return new
            for separator in ("/", "\\"):
                prefix = candidate + separator
                if value.startswith(prefix):
                    suffix = value[len(candidate):]
                    if "\\" in suffix:
                        suffix = suffix.replace("\\", "/")
                    return new + suffix
        return value

    def relocate_string(value):
        nonlocal state_change_count
        original = value
        for _ in range(len(relocations) + 1):
            before_pass = value
            for old, new in relocations:
                value = replace_path_prefix(value, old, new)
                value = collapse_repeated_destination(value, new)
            if value == before_pass:
                break
        if value != original:
            state_change_count += 1
        return value

    def relocate_json(value):
        if isinstance(value, str):
            return relocate_string(value)
        if isinstance(value, list):
            return [relocate_json(item) for item in value]
        if isinstance(value, dict):
            return {
                relocate_string(key) if isinstance(key, str) else key: relocate_json(item)
                for key, item in value.items()
            }
        return value

    updated_state = relocate_json(state)
    cwd_updates = []
    for row in connection.execute("SELECT id, cwd FROM threads"):
        old_cwd = row["cwd"]
        new_cwd = old_cwd
        for _ in range(len(relocations) + 1):
            before_pass = new_cwd
            for old, new in relocations:
                new_cwd = replace_path_prefix(new_cwd, old, new)
                new_cwd = collapse_repeated_destination(new_cwd, new)
            if new_cwd == before_pass:
                break
        if new_cwd != old_cwd:
            cwd_updates.append((new_cwd, row["id"]))

    if not state_change_count and not cwd_updates:
        result["project_relocation_status"] = "ok"
        return

    if create_backups:
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        if cwd_updates:
            database_backup(
                connection,
                RECOVERY_DIR / "pre-project-move-{}.sqlite".format(stamp),
            )
        if state_change_count:
            shutil.copy2(
                GLOBAL_STATE_FILE,
                RECOVERY_DIR / "pre-project-move-{}.json".format(stamp),
            )

    if cwd_updates:
        connection.executemany("UPDATE threads SET cwd=? WHERE id=?", cwd_updates)
        if commit_changes:
            connection.commit()
    if state_change_count:
        atomic_json_write(GLOBAL_STATE_FILE, updated_state)

    result["project_state_strings_updated"] = state_change_count
    result["thread_cwds_updated"] = len(cwd_updates)
    result["project_relocation_status"] = "repaired"


def repair_project_assignments(connection, result, create_backups=True):
    """Rebuild thread-to-local-project mappings from project roots and thread cwd."""
    result["project_assignment_count_before"] = 0
    result["project_assignment_count_after"] = 0
    result["project_assignments_added"] = []
    result["project_assignments_updated"] = []
    result["projectless_entries_removed"] = []
    result["sidebar_order_status"] = "not_checked"
    result["sidebar_order_project_count_before"] = 0
    result["sidebar_order_project_count_after"] = 0
    result["sidebar_order_threads_added"] = []
    result["sidebar_order_projects_updated"] = []
    if not GLOBAL_STATE_FILE.exists():
        result["project_assignment_status"] = "global_state_missing"
        result["sidebar_order_status"] = "global_state_missing"
        return

    try:
        state = json.loads(GLOBAL_STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        result["project_assignment_status"] = "global_state_error: {}".format(error)
        result["sidebar_order_status"] = "global_state_error: {}".format(error)
        return

    projects = state.get("local-projects")
    if not isinstance(projects, dict):
        result["project_assignment_status"] = "local_projects_missing"
        result["sidebar_order_status"] = "local_projects_missing"
        return

    root_to_project = {}
    for project_id, project in projects.items():
        if not isinstance(project, dict):
            continue
        for root in project.get("rootPaths") or []:
            if isinstance(root, str) and root:
                root_to_project[os.path.normpath(root)] = project_id

    assignments = state.get("thread-project-assignments")
    if not isinstance(assignments, dict):
        assignments = {}
        state["thread-project-assignments"] = assignments
    result["project_assignment_count_before"] = len(assignments)

    projectless = state.get("projectless-thread-ids")
    if not isinstance(projectless, list):
        projectless = []
    projectless_set = {item for item in projectless if isinstance(item, str)}

    eligible_rows = list(connection.execute(
        """
        SELECT id, cwd, thread_source, recency_at_ms, updated_at_ms, created_at_ms
        FROM threads
        WHERE archived=0 AND (agent_path IS NULL OR agent_path='')
        """
    ))
    project_threads = {}
    for row in eligible_rows:
        if row["thread_source"] not in (None, "", "user"):
            continue
        normalized_cwd = os.path.normpath(row["cwd"])
        project_id = root_to_project.get(normalized_cwd)
        if project_id is None:
            continue
        project_threads.setdefault(project_id, []).append(row)
        expected = {
            "projectKind": "local",
            "projectId": project_id,
            "cwd": row["cwd"],
            "pendingCoreUpdate": False,
        }
        existing = assignments.get(row["id"])
        if existing is None:
            assignments[row["id"]] = expected
            result["project_assignments_added"].append(row["id"])
        elif existing != expected:
            assignments[row["id"]] = expected
            result["project_assignments_updated"].append(row["id"])
        if row["id"] in projectless_set:
            projectless_set.remove(row["id"])
            result["projectless_entries_removed"].append(row["id"])

    state["projectless-thread-ids"] = [
        item for item in projectless if item in projectless_set
    ]
    result["project_assignment_count_after"] = len(assignments)

    sidebar_orders = state.get("sidebar-project-thread-orders")
    if not isinstance(sidebar_orders, dict):
        sidebar_orders = {}
        state["sidebar-project-thread-orders"] = sidebar_orders
    result["sidebar_order_project_count_before"] = len(sidebar_orders)

    known_thread_ids = {row["id"] for row in eligible_rows}
    for project_id, rows in project_threads.items():
        rows.sort(
            key=lambda row: (
                row["recency_at_ms"] or row["updated_at_ms"] or row["created_at_ms"] or 0,
                row["id"],
            ),
            reverse=True,
        )
        expected_thread_ids = [row["id"] for row in rows]
        existing_order = sidebar_orders.get(project_id)
        if not isinstance(existing_order, dict):
            existing_order = {}
        existing_thread_ids = existing_order.get("threadIds")
        if not isinstance(existing_thread_ids, list):
            existing_thread_ids = []

        transient_thread_ids = [
            thread_id
            for thread_id in existing_thread_ids
            if isinstance(thread_id, str)
            and thread_id not in known_thread_ids
            and thread_id.startswith("client-new-thread:")
        ]
        final_thread_ids = transient_thread_ids + [
            thread_id
            for thread_id in expected_thread_ids
            if thread_id not in transient_thread_ids
        ]

        if existing_thread_ids != final_thread_ids:
            added = [
                thread_id
                for thread_id in final_thread_ids
                if thread_id not in existing_thread_ids
            ]
            result["sidebar_order_threads_added"].extend(added)
            result["sidebar_order_projects_updated"].append(project_id)
            sidebar_orders[project_id] = {
                **existing_order,
                "threadIds": final_thread_ids,
            }

    result["sidebar_order_project_count_after"] = len(sidebar_orders)
    if result["sidebar_order_projects_updated"]:
        result["sidebar_order_status"] = "repaired"
    else:
        result["sidebar_order_status"] = "ok"

    changes = (
        result["project_assignments_added"]
        or result["project_assignments_updated"]
        or result["projectless_entries_removed"]
        or result["sidebar_order_projects_updated"]
    )
    if not changes:
        result["project_assignment_status"] = "ok"
        return

    if create_backups:
        backup_name = "pre-project-repair-{}.json".format(
            dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        )
        shutil.copy2(GLOBAL_STATE_FILE, RECOVERY_DIR / backup_name)
    atomic_json_write(GLOBAL_STATE_FILE, state)
    result["project_assignment_status"] = "repaired"


def open_state_db():
    connection = sqlite3.connect(str(STATE_DB), timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout=30000")
    return connection


def table_columns(connection):
    return [row[1] for row in connection.execute("PRAGMA table_info(threads)")]


def database_backup(source_connection, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=destination.name + ".", dir=str(destination.parent))
    os.close(fd)
    try:
        target = sqlite3.connect(temp_name)
        try:
            source_connection.backup(target)
        finally:
            target.close()
        os.replace(temp_name, destination)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


@contextmanager
def recovery_lock(lock_file):
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    with lock_file.open("a+", encoding="utf-8") as lock_handle:
        if fcntl is not None:
            try:
                fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
            try:
                yield True
            finally:
                try:
                    fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            return

        if msvcrt is None:
            yield True
            return

        try:
            lock_handle.seek(0, os.SEEK_END)
            if lock_handle.tell() == 0:
                lock_handle.write("0")
                lock_handle.flush()
            lock_handle.seek(0)
            msvcrt.locking(lock_handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            try:
                lock_handle.seek(0)
                msvcrt.locking(lock_handle.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass


def backup_candidates():
    results = []
    if SNAPSHOT_DB.exists():
        results.append(SNAPSHOT_DB)
    patterns = (
        CODEX_DIR / "backups",
        CODEX_DIR / "backups_state",
    )
    historical = []
    for root in patterns:
        if root.exists():
            historical.extend(root.rglob("state_5.sqlite"))
    historical.sort(key=lambda item: item.stat().st_mtime, reverse=True)
    for path in historical:
        if path != STATE_DB and path not in results:
            results.append(path)
    return results


def rows_from_backup(path, wanted_ids, current_columns):
    if not wanted_ids or not path.exists():
        return []
    source = None
    try:
        source = sqlite3.connect("file:{}?mode=ro".format(path), uri=True, timeout=5)
        source.row_factory = sqlite3.Row
        source_columns = [row[1] for row in source.execute("PRAGMA table_info(threads)")]
        columns = [name for name in current_columns if name in source_columns]
        if "id" not in columns:
            return []
        placeholders = ",".join("?" for _ in wanted_ids)
        sql = "SELECT {} FROM threads WHERE id IN ({})".format(
            ",".join('"{}"'.format(name) for name in columns), placeholders
        )
        return [(columns, dict(row)) for row in source.execute(sql, list(wanted_ids))]
    except (sqlite3.Error, OSError):
        return []
    finally:
        if source is not None:
            try:
                source.close()
            except Exception:
                pass


def insert_row(connection, columns, values):
    present = [name for name in columns if name in values]
    sql = "INSERT OR IGNORE INTO threads ({}) VALUES ({})".format(
        ",".join('"{}"'.format(name) for name in present),
        ",".join("?" for _ in present),
    )
    cursor = connection.execute(sql, [values[name] for name in present])
    return cursor.rowcount == 1


def parse_iso_epoch(value, fallback):
    if not value:
        return fallback
    try:
        return int(dt.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
    except (TypeError, ValueError):
        return fallback


def first_text_message(payload):
    if not isinstance(payload, dict) or payload.get("role") != "user":
        return ""
    content = payload.get("content")
    if isinstance(content, str):
        return content.strip()
    texts = []
    if isinstance(content, list):
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") in ("input_text", "text") and isinstance(item.get("text"), str):
                texts.append(item["text"].strip())
    message = "\n".join(text for text in texts if text).strip()
    injected_prefixes = (
        "<recommended_plugins>",
        "<environment_context>",
        "<app-context>",
        "<apps_instructions>",
        "<plugins_instructions>",
        "<skills_instructions>",
    )
    if message.startswith(injected_prefixes):
        return ""
    return message


def parse_rollout(path, session_id, current_columns, active_provider, available_providers):
    metadata = {}
    context = {}
    first_message = ""
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle):
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                item_type = item.get("type")
                payload = item.get("payload")
                if item_type == "session_meta" and isinstance(payload, dict) and not metadata:
                    metadata = payload
                elif item_type == "turn_context" and isinstance(payload, dict) and not context:
                    context = payload
                elif item_type == "response_item" and isinstance(payload, dict) and not first_message:
                    first_message = first_text_message(payload)
                if metadata and context and first_message:
                    break
                if line_number >= 5000:
                    break
    except OSError:
        return None

    file_mtime = int(path.stat().st_mtime)
    created = parse_iso_epoch(metadata.get("timestamp"), file_mtime)
    clean_preview = " ".join(first_message.split())
    if not clean_preview:
        clean_preview = "恢复的会话 {}".format(session_id)
    title = clean_preview[:120]
    archived = 1 if is_relative_to(path, CODEX_DIR / "archived_sessions") else 0
    source = metadata.get("source") or "vscode"
    if not isinstance(source, str):
        source = json.dumps(source, ensure_ascii=False, sort_keys=True)
    sandbox = context.get("sandbox_policy") or {"type": "disabled"}
    if not isinstance(sandbox, str):
        sandbox = json.dumps(sandbox, ensure_ascii=False, separators=(",", ":"))

    recorded_provider = metadata.get("model_provider") or active_provider
    if recorded_provider not in available_providers:
        recorded_provider = active_provider
    values = {
        "id": session_id,
        "rollout_path": str(path),
        "created_at": created,
        "updated_at": file_mtime,
        "source": source,
        "model_provider": recorded_provider,
        "cwd": context.get("cwd") or metadata.get("cwd") or str(CODEX_DIR),
        "title": title,
        "sandbox_policy": sandbox,
        "approval_mode": context.get("approval_policy") or "never",
        "tokens_used": 0,
        "has_user_event": 0,
        "archived": archived,
        "archived_at": file_mtime if archived else None,
        "git_sha": None,
        "git_branch": None,
        "git_origin_url": None,
        "cli_version": metadata.get("cli_version") or "",
        "first_user_message": first_message or clean_preview,
        "agent_nickname": None,
        "agent_role": None,
        "memory_mode": "enabled",
        "model": context.get("model"),
        "reasoning_effort": context.get("effort"),
        "agent_path": None,
        "created_at_ms": created * 1000,
        "updated_at_ms": file_mtime * 1000,
        "thread_source": metadata.get("thread_source") or "user",
        "preview": clean_preview[:500],
        "recency_at": file_mtime,
        "recency_at_ms": file_mtime * 1000,
        "history_mode": "legacy",
        "name": None,
        "is_pinned": 0,
    }
    return {key: value for key, value in values.items() if key in current_columns}


def run_recovery(reason, mode="full"):
    mapping_only = mode == "mapping-only"
    status_file = LITE_STATUS_FILE if mapping_only else STATUS_FILE
    log_file = LITE_LOG_FILE if mapping_only else LOG_FILE
    RECOVERY_DIR.mkdir(parents=True, exist_ok=True)
    checked_at = utc_now()
    session_files, duplicates = collect_session_files()
    active_provider, available_providers = provider_configuration()
    result = {
        "checked_at": checked_at,
        "reason": reason,
        "mode": mode,
        "state_db": str(STATE_DB),
        "active_model_provider": active_provider,
        "available_model_providers": sorted(available_providers),
        "session_file_count": len(session_files),
        "duplicate_session_ids": duplicates,
        "database_integrity": "not_checked",
        "thread_rows_before": 0,
        "duplicate_thread_aliases": [],
        "removed_duplicate_thread_rows": [],
        "removed_duplicate_thread_row_count": 0,
        "unlinked_before": [],
        "restored_from_known_rows": [],
        "reconstructed_from_rollouts": [],
        "repaired_paths": [],
        "provider_rebindings": [],
        "provider_rebinding_targets": {},
        "provider_history_audited_count": 0,
        "provider_bindings_preserved": [],
        "provider_bindings_preserved_count": 0,
        "provider_history_migrated": [],
        "provider_history_migrated_count": 0,
        "provider_history_backup_dir": "",
        "provider_history_backups_pruned": [],
        "provider_history_backups_pruned_count": 0,
        "provider_migration_blocked": [],
        "provider_migration_blocked_count": 0,
        "unresolved_after": [],
        "status": "error",
    }

    if not STATE_DB.exists():
        result["status"] = "state_db_missing"
        atomic_json_write(status_file, result)
        append_log(result, log_file)
        notify("找不到本地会话数据库，未能完成恢复")
        return 3

    connection = open_state_db()
    try:
        integrity_rows = [row[0] for row in connection.execute("PRAGMA integrity_check")]
        result["database_integrity"] = "; ".join(integrity_rows)
        if integrity_rows != ["ok"]:
            result["status"] = "database_integrity_error"
            atomic_json_write(status_file, result)
            append_log(result, log_file)
            notify("会话数据库完整性异常，已停止自动写入并保留现场")
            return 3

        if mapping_only:
            history_reports = {}
            blocked_provider_ids = set()
        else:
            history_reports = migrate_provider_histories(
                session_files,
                active_provider,
                available_providers,
                result,
            )
            blocked_provider_ids = {
                item["session_id"] for item in result["provider_migration_blocked"]
            }

        columns = table_columns(connection)
        existing_rows = {row["id"]: dict(row) for row in connection.execute("SELECT * FROM threads")}
        result["thread_rows_before"] = len(existing_rows)
        thread_aliases = duplicate_thread_aliases(existing_rows)
        alias_ids = {item["thread_id"] for item in thread_aliases}
        result["duplicate_thread_aliases"] = thread_aliases
        wanted = sorted(set(session_files) - set(existing_rows))
        result["unlinked_before"] = wanted

        if mapping_only:
            provider_rebind_plan = []
        else:
            provider_rebind_plan = provider_rebind_candidates(
                existing_rows,
                active_provider,
                available_providers,
                blocked_provider_ids,
                history_reports,
            )
            provider_rebind_plan = [
                item for item in provider_rebind_plan if item[0] not in alias_ids
            ]
        provider_rebind_ids = [session_id for session_id, _ in provider_rebind_plan]
        repairs_needed = bool(wanted or provider_rebind_ids or alias_ids)
        for session_id, row in existing_rows.items():
            mapped_path = session_files.get(session_id)
            if mapped_path is None:
                continue
            recorded_path = Path(row["rollout_path"])
            if not recorded_path.exists():
                repairs_needed = True
                result["repaired_paths"].append(session_id)

        if repairs_needed and not mapping_only:
            backup_name = "pre-repair-{}.sqlite".format(
                dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            )
            database_backup(connection, RECOVERY_DIR / backup_name)

        for alias_id in sorted(alias_ids):
            cursor = connection.execute("DELETE FROM threads WHERE id=?", (alias_id,))
            if cursor.rowcount == 1:
                result["removed_duplicate_thread_rows"].append(alias_id)
        result["removed_duplicate_thread_row_count"] = len(
            result["removed_duplicate_thread_rows"]
        )

        remaining = set(wanted)
        if not mapping_only:
            for source_db in backup_candidates():
                if not remaining:
                    break
                for source_columns, row in rows_from_backup(source_db, remaining, columns):
                    session_id = row.get("id")
                    if session_id in remaining and insert_row(connection, source_columns, row):
                        result["restored_from_known_rows"].append(session_id)
                        remaining.remove(session_id)

        for session_id in sorted(remaining):
            values = parse_rollout(
                session_files[session_id],
                session_id,
                columns,
                active_provider,
                available_providers,
            )
            if values and insert_row(connection, columns, values):
                result["reconstructed_from_rollouts"].append(session_id)

        if provider_rebind_plan:
            for session_id, target_provider in provider_rebind_plan:
                connection.execute(
                    "UPDATE threads SET model_provider=? WHERE id=?",
                    (target_provider, session_id),
                )
                result["provider_rebinding_targets"][session_id] = target_provider
            result["provider_rebindings"] = provider_rebind_ids

        # Repair stale rollout paths after all missing rows have been restored.
        rows_after_insert = {row["id"]: dict(row) for row in connection.execute("SELECT * FROM threads")}
        for session_id, mapped_path in session_files.items():
            row = rows_after_insert.get(session_id)
            if row is None:
                continue
            recorded_path = Path(row["rollout_path"])
            if not recorded_path.exists() or session_id in wanted:
                archived = (
                    1
                    if is_relative_to(mapped_path, CODEX_DIR / "archived_sessions")
                    else 0
                )
                connection.execute(
                    "UPDATE threads SET rollout_path=?, archived=? WHERE id=?",
                    (str(mapped_path), archived, session_id),
                )

        if not mapping_only:
            connection.commit()
        repair_relocated_project_paths(
            connection,
            result,
            create_backups=not mapping_only,
            commit_changes=not mapping_only,
        )
        if mapping_only:
            integrity_after = [row[0] for row in connection.execute("PRAGMA integrity_check")]
            result["database_integrity_after"] = "; ".join(integrity_after)
            if integrity_after != ["ok"]:
                connection.rollback()
                result["status"] = "database_integrity_error_after_repair"
                atomic_json_write(status_file, result)
                append_log(result, log_file)
                notify("轻量映射后的数据库完整性异常，数据库写入已回滚")
                return 3
            connection.commit()
        repair_project_assignments(
            connection,
            result,
            create_backups=not mapping_only,
        )
        linked_ids = {row[0] for row in connection.execute("SELECT id FROM threads")}
        result["unresolved_after"] = sorted(set(session_files) - linked_ids)
        result["thread_rows_after"] = len(linked_ids)
        restored_count = len(result["restored_from_known_rows"]) + len(
            result["reconstructed_from_rollouts"]
        )
        result["restored_count"] = restored_count
        result["provider_rebinding_count"] = len(result["provider_rebindings"])
        if result["provider_migration_blocked"] and not mapping_only:
            result["status"] = "provider_migration_blocked"
        elif result["unresolved_after"]:
            result["status"] = "unresolved"
        else:
            result["status"] = "ok"
        restart_reasons = []
        if not mapping_only:
            if result["provider_rebindings"]:
                restart_reasons.append("model_provider_rebound")
            if result["provider_history_migrated"]:
                restart_reasons.append("provider_history_migrated")
        result["restart_required"] = bool(restart_reasons)
        result["restart_reason"] = ",".join(restart_reasons)

        if result["status"] == "ok" and not mapping_only:
            database_backup(connection, SNAPSHOT_DB)

        atomic_json_write(status_file, result)
        append_log(result, log_file)

        repaired_total = (
            restored_count
            + len(result["provider_rebindings"])
            + len(result["provider_history_migrated"])
            + len(result["removed_duplicate_thread_rows"])
        )
        if repaired_total:
            notify("已自动恢复 {} 个会话链接".format(repaired_total))
        elif result["provider_migration_blocked"]:
            notify(
                "有 {} 个会话因历史格式不兼容而停止重绑".format(
                    len(result["provider_migration_blocked"])
                )
            )
        elif result["unresolved_after"]:
            notify("仍有 {} 个会话未链接，请检查恢复状态".format(len(result["unresolved_after"])))
        return 0 if result["status"] == "ok" else 2
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reason", default="manual")
    parser.add_argument(
        "--mode",
        choices=("mapping-only",),
        default="mapping-only",
    )
    args = parser.parse_args()
    RECOVERY_DIR.mkdir(parents=True, exist_ok=True)
    mapping_only = args.mode == "mapping-only"
    status_file = LITE_STATUS_FILE if mapping_only else STATUS_FILE
    log_file = LITE_LOG_FILE if mapping_only else LOG_FILE
    lock_file = LITE_LOCK_FILE if mapping_only else LOCK_FILE
    with recovery_lock(lock_file) as locked:
        if not locked:
            return 0
        try:
            return run_recovery(args.reason, mode=args.mode)
        except Exception as error:
            payload = {
                "checked_at": utc_now(),
                "reason": args.reason,
                "mode": args.mode,
                "status": "exception",
                "error": "{}: {}".format(type(error).__name__, error),
            }
            atomic_json_write(status_file, payload)
            append_log(payload, log_file)
            notify("自动恢复发生异常，现场已保留")
            return 4


if __name__ == "__main__":
    sys.exit(main())

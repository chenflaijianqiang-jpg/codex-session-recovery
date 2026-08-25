#!/usr/bin/env python3
"""Audit and repair Codex session-file to thread-index links."""

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None

CODEX_DIR = Path(
    os.environ.get(
        "CODEX_SESSION_RECOVERY_TEST_ROOT",
        os.environ.get("CODEX_HOME", str(Path.home() / ".codex")),
    )
).expanduser()
STATE_DB = CODEX_DIR / "state_5.sqlite"
RECOVERY_DIR = CODEX_DIR / "session-recovery"
SNAPSHOT_DB = RECOVERY_DIR / "known-good-state.sqlite"
STATUS_FILE = RECOVERY_DIR / "latest.json"
LOG_FILE = RECOVERY_DIR / "recovery.log.jsonl"
LOCK_FILE = RECOVERY_DIR / "recovery.lock"
CONFIG_FILE = CODEX_DIR / "config.toml"
GLOBAL_STATE_FILE = CODEX_DIR / ".codex-global-state.json"
PROJECT_RELOCATIONS_FILE = RECOVERY_DIR / "project-relocations.json"
UUID_RE = re.compile(
    r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl$"
)
CUSTOM_RESPONSE_MESSAGE_RE = re.compile(r"^resp_(.+)_msg$")
NON_TRIGGER_REASONS = frozenset({"agent-start", "account-change", "client-stop"})


def configure_paths(codex_home):
    """Configure module paths before running recovery."""
    global CODEX_DIR
    global STATE_DB
    global RECOVERY_DIR
    global SNAPSHOT_DB
    global STATUS_FILE
    global LOG_FILE
    global LOCK_FILE
    global CONFIG_FILE
    global GLOBAL_STATE_FILE
    global PROJECT_RELOCATIONS_FILE

    CODEX_DIR = Path(codex_home).expanduser()
    STATE_DB = CODEX_DIR / "state_5.sqlite"
    RECOVERY_DIR = CODEX_DIR / "session-recovery"
    SNAPSHOT_DB = RECOVERY_DIR / "known-good-state.sqlite"
    STATUS_FILE = RECOVERY_DIR / "latest.json"
    LOG_FILE = RECOVERY_DIR / "recovery.log.jsonl"
    LOCK_FILE = RECOVERY_DIR / "recovery.lock"
    CONFIG_FILE = CODEX_DIR / "config.toml"
    GLOBAL_STATE_FILE = CODEX_DIR / ".codex-global-state.json"
    PROJECT_RELOCATIONS_FILE = RECOVERY_DIR / "project-relocations.json"


def utc_now():
    return dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")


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


def append_log(payload):
    with LOG_FILE.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")


def notify(message):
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


def collect_session_files():
    candidates = []
    for base in (CODEX_DIR / "sessions", CODEX_DIR / "archived_sessions"):
        if base.exists():
            candidates.extend(base.rglob("rollout-*.jsonl"))

    by_id = {}
    duplicates = {}
    for path in sorted(candidates):
        match = UUID_RE.search(path.name)
        if not match:
            continue
        session_id = match.group(1)
        previous = by_id.get(session_id)
        if previous is None:
            by_id[session_id] = path
            continue
        duplicates.setdefault(session_id, [str(previous)]).append(str(path))
        # Prefer the active-session copy when both active and archived files exist.
        if "/sessions/" in str(path) and "/archived_sessions/" in str(previous):
            by_id[session_id] = path
    return by_id, duplicates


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
    except OSError:
        pass
    return active, available


def audit_provider_history(path, active_provider):
    """Classify whether a rollout can safely move to the active provider."""
    source_provider = None
    message_rewrites = {}
    function_id_rewrites = {}
    provider_metadata_rewrites = {}
    empty_calls = {}
    outputs = {}
    blockers = []

    try:
        rows = []
        with path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle):
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    if line.strip():
                        blockers.append("malformed_json:line_{}".format(line_number + 1))
                    continue
                rows.append((line_number, row))
                payload = row.get("payload")
                if row.get("type") == "session_meta" and isinstance(payload, dict):
                    if source_provider is None:
                        source_provider = payload.get("model_provider") or "openai"
                    recorded_provider = payload.get("model_provider")
                    if recorded_provider and recorded_provider != active_provider:
                        provider_metadata_rewrites[line_number] = active_provider
                    continue
                if row.get("type") != "response_item" or not isinstance(payload, dict):
                    continue
                if payload.get("type") == "function_call_output":
                    call_id = payload.get("call_id")
                    if isinstance(call_id, str) and call_id:
                        outputs[call_id] = (line_number, payload.get("output"))
                elif active_provider == "openai" and payload.get("type") == "function_call" and (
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
        normalize_for_openai = active_provider == "openai"
        if provider_switch and not normalize_for_openai:
            blockers.append(
                "unsupported_provider_migration:{}->{}".format(
                    source_provider, active_provider
                )
            )
        drop_lines = set()
        for call_id, call_line in empty_calls.items() if normalize_for_openai else ():
            output_entry = outputs.get(call_id)
            output_value = output_entry[1] if output_entry else None
            if (
                output_entry is not None
                and isinstance(output_value, str)
                and output_value.strip().startswith("unsupported call:")
            ):
                drop_lines.update((call_line, output_entry[0]))
            else:
                blockers.append("empty_function_name")

        existing_ids = {
            row["payload"].get("id")
            for _, row in rows
            if row.get("type") == "response_item"
            and isinstance(row.get("payload"), dict)
            and isinstance(row["payload"].get("id"), str)
        }
        for line_number, row in rows:
            payload = row.get("payload")
            if (
                line_number in drop_lines
                or row.get("type") != "response_item"
                or not isinstance(payload, dict)
            ):
                continue
            item_type = payload.get("type")
            item_id = payload.get("id")
            if normalize_for_openai and item_type == "message" and isinstance(item_id, str) and item_id:
                match = CUSTOM_RESPONSE_MESSAGE_RE.match(item_id)
                if match:
                    new_id = "msg_{}".format(match.group(1))
                    if new_id in existing_ids and new_id != item_id:
                        blockers.append("message_id_collision:{}".format(item_id))
                    else:
                        message_rewrites[line_number] = new_id
                elif not item_id.startswith("msg_"):
                    blockers.append("unsupported_message_id:{}".format(item_id))
            elif normalize_for_openai and item_type == "function_call" and isinstance(item_id, str):
                if item_id.startswith("ctc_"):
                    new_id = "fc_{}".format(item_id[4:])
                    if new_id in existing_ids and new_id != item_id:
                        blockers.append("function_id_collision:{}".format(item_id))
                    else:
                        function_id_rewrites[line_number] = new_id
    except OSError as error:
        blockers.append("rollout_read_error:{}".format(error))

    blockers = sorted(set(blockers))
    rewrite_required = bool(
        provider_metadata_rewrites or message_rewrites or function_id_rewrites or drop_lines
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
    metadata_rewrites = report.get("_provider_metadata_rewrites") or {}
    drop_lines = set(report.get("_drop_line_numbers") or [])
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with path.open("r", encoding="utf-8") as source, os.fdopen(fd, "w", encoding="utf-8") as target:
            for line_number, line in enumerate(source):
                if line_number in drop_lines:
                    continue
                if line_number not in metadata_rewrites and line_number not in message_rewrites and line_number not in function_id_rewrites:
                    target.write(line)
                    continue
                row = json.loads(line)
                if line_number in metadata_rewrites:
                    row["payload"]["model_provider"] = metadata_rewrites[line_number]
                if line_number in message_rewrites:
                    row["payload"]["id"] = message_rewrites[line_number]
                if line_number in function_id_rewrites:
                    row["payload"]["id"] = function_id_rewrites[line_number]
                target.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            target.flush()
            os.fsync(target.fileno())
        shutil.copystat(path, temp_name)
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def migrate_provider_histories(session_files, active_provider, result):
    """Audit all rollouts and migrate only histories with deterministic fixes."""
    reports = {session_id: audit_provider_history(path, active_provider) for session_id, path in session_files.items()}
    migratable = [
        (session_id, session_files[session_id], report)
        for session_id, report in reports.items()
        if report["status"] == "migratable"
    ]
    blocked = [
        {
            "session_id": session_id,
            "rollout_path": str(session_files[session_id]),
            "source_provider": report["source_provider"],
            "blockers": report["blockers"],
        }
        for session_id, report in reports.items()
        if report["status"] == "blocked"
    ]
    migrated = []
    backup_dir = None
    if migratable:
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup_dir = RECOVERY_DIR / "pre-provider-history-migration-{}".format(stamp)
        backup_dir.mkdir(parents=True, exist_ok=False)
        manifest = {"created_at": utc_now(), "active_provider": active_provider, "files": []}
        for session_id, path, report in migratable:
            backup_path = backup_dir / path.name
            shutil.copy2(path, backup_path)
            manifest["files"].append({
                "session_id": session_id,
                "rollout_path": str(path),
                "backup_path": str(backup_path),
                "provider_metadata_updated": report["provider_metadata_to_update"],
                "message_ids_normalized": report["message_ids_to_normalize"],
                "function_ids_normalized": report["function_ids_to_normalize"],
                "failed_tool_pairs_removed": report["failed_tool_pairs_to_remove"],
            })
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
                blocked.append({
                    "session_id": session_id,
                    "rollout_path": str(path),
                    "source_provider": report["source_provider"],
                    "blockers": ["migration_error:{}: {}".format(type(error).__name__, error)],
                })

    result.update({
        "provider_history_audited_count": len(reports),
        "provider_history_migrated": migrated,
        "provider_history_migrated_count": len(migrated),
        "provider_history_backup_dir": str(backup_dir) if backup_dir else "",
        "provider_migration_blocked": blocked,
        "provider_migration_blocked_count": len(blocked),
    })
    return reports


def repair_relocated_project_paths(connection, result):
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

    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    if cwd_updates:
        database_backup(connection, RECOVERY_DIR / "pre-project-move-{}.sqlite".format(stamp))
    if state_change_count:
        shutil.copy2(
            GLOBAL_STATE_FILE,
            RECOVERY_DIR / "pre-project-move-{}.json".format(stamp),
        )

    if cwd_updates:
        connection.executemany("UPDATE threads SET cwd=? WHERE id=?", cwd_updates)
        connection.commit()
    if state_change_count:
        atomic_json_write(GLOBAL_STATE_FILE, updated_state)

    result["project_state_strings_updated"] = state_change_count
    result["thread_cwds_updated"] = len(cwd_updates)
    result["project_relocation_status"] = "repaired"


def repair_project_assignments(connection, result):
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
    archived = 1 if "/archived_sessions/" in str(path) else 0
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


def run_recovery(reason):
    if reason in NON_TRIGGER_REASONS:
        return 0
    RECOVERY_DIR.mkdir(parents=True, exist_ok=True)
    checked_at = utc_now()
    session_files, duplicates = collect_session_files()
    active_provider, available_providers = provider_configuration()
    result = {
        "checked_at": checked_at,
        "reason": reason,
        "state_db": str(STATE_DB),
        "active_model_provider": active_provider,
        "available_model_providers": sorted(available_providers),
        "session_file_count": len(session_files),
        "duplicate_session_ids": duplicates,
        "database_integrity": "not_checked",
        "thread_rows_before": 0,
        "unlinked_before": [],
        "restored_from_known_rows": [],
        "reconstructed_from_rollouts": [],
        "repaired_paths": [],
        "provider_rebindings": [],
        "provider_history_audited_count": 0,
        "provider_history_migrated": [],
        "provider_history_migrated_count": 0,
        "provider_history_backup_dir": "",
        "provider_migration_blocked": [],
        "provider_migration_blocked_count": 0,
        "unresolved_after": [],
        "status": "error",
    }

    if active_provider not in available_providers:
        result["status"] = "model_provider_not_found"
        result["provider_configuration_error"] = (
            "Model provider {!r} is not declared in config.toml".format(active_provider)
        )
        atomic_json_write(STATUS_FILE, result)
        append_log(result)
        notify("当前模型提供方未配置，已停止自动写入")
        return 3

    if not STATE_DB.exists():
        result["status"] = "state_db_missing"
        atomic_json_write(STATUS_FILE, result)
        append_log(result)
        notify("找不到本地会话数据库，未能完成恢复")
        return 3

    connection = open_state_db()
    try:
        integrity_rows = [row[0] for row in connection.execute("PRAGMA integrity_check")]
        result["database_integrity"] = "; ".join(integrity_rows)
        if integrity_rows != ["ok"]:
            result["status"] = "database_integrity_error"
            atomic_json_write(STATUS_FILE, result)
            append_log(result)
            notify("会话数据库完整性异常，已停止自动写入并保留现场")
            return 3

        history_reports = migrate_provider_histories(session_files, active_provider, result)
        blocked_provider_ids = {
            item["session_id"] for item in result["provider_migration_blocked"]
        }

        columns = table_columns(connection)
        existing_rows = {row["id"]: dict(row) for row in connection.execute("SELECT * FROM threads")}
        result["thread_rows_before"] = len(existing_rows)
        wanted = sorted(set(session_files) - set(existing_rows))
        result["unlinked_before"] = wanted

        provider_rebind_ids = sorted(
            session_id
            for session_id, row in existing_rows.items()
            if row.get("model_provider") != active_provider
            and session_id not in blocked_provider_ids
            and history_reports.get(session_id, {}).get("status") != "blocked"
        )
        repairs_needed = bool(wanted or provider_rebind_ids)
        for session_id, row in existing_rows.items():
            mapped_path = session_files.get(session_id)
            if mapped_path is None:
                continue
            recorded_path = Path(row["rollout_path"])
            if not recorded_path.exists():
                repairs_needed = True
                result["repaired_paths"].append(session_id)

        if repairs_needed:
            backup_name = "pre-repair-{}.sqlite".format(
                dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            )
            database_backup(connection, RECOVERY_DIR / backup_name)

        remaining = set(wanted) - blocked_provider_ids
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

        if provider_rebind_ids:
            placeholders = ",".join("?" for _ in provider_rebind_ids)
            connection.execute(
                "UPDATE threads SET model_provider=? WHERE id IN ({})".format(placeholders),
                [active_provider] + provider_rebind_ids,
            )
            result["provider_rebindings"] = provider_rebind_ids

        # Repair stale rollout paths after all missing rows have been restored.
        rows_after_insert = {row["id"]: dict(row) for row in connection.execute("SELECT * FROM threads")}
        for session_id, mapped_path in session_files.items():
            row = rows_after_insert.get(session_id)
            if row is None:
                continue
            recorded_path = Path(row["rollout_path"])
            if not recorded_path.exists() or session_id in wanted:
                archived = 1 if "/archived_sessions/" in str(mapped_path) else 0
                connection.execute(
                    "UPDATE threads SET rollout_path=?, archived=? WHERE id=?",
                    (str(mapped_path), archived, session_id),
                )

        connection.commit()
        repair_relocated_project_paths(connection, result)
        repair_project_assignments(connection, result)
        linked_ids = {row[0] for row in connection.execute("SELECT id FROM threads")}
        result["unresolved_after"] = sorted(set(session_files) - linked_ids)
        result["thread_rows_after"] = len(linked_ids)
        restored_count = len(result["restored_from_known_rows"]) + len(
            result["reconstructed_from_rollouts"]
        )
        result["restored_count"] = restored_count
        result["provider_rebinding_count"] = len(result["provider_rebindings"])
        if result["provider_migration_blocked"]:
            result["status"] = "provider_migration_blocked"
        elif result["unresolved_after"]:
            result["status"] = "unresolved"
        else:
            result["status"] = "ok"
        restart_reasons = []
        if result["provider_rebindings"]:
            restart_reasons.append("model_provider_rebound")
        if result["provider_history_migrated"]:
            restart_reasons.append("provider_history_migrated")
        result["restart_required"] = bool(restart_reasons)
        result["restart_reason"] = ",".join(restart_reasons)

        if result["status"] == "ok":
            database_backup(connection, SNAPSHOT_DB)

        atomic_json_write(STATUS_FILE, result)
        append_log(result)

        repaired_total = (
            restored_count
            + len(result["provider_rebindings"])
            + len(result["provider_history_migrated"])
        )
        if repaired_total:
            notify("已自动恢复 {} 个会话链接".format(repaired_total))
        elif result["unresolved_after"]:
            notify("仍有 {} 个会话未链接，请检查恢复状态".format(len(result["unresolved_after"])))
        return 0 if result["status"] == "ok" else 2
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reason", default="manual")
    parser.add_argument(
        "--codex-home",
        default=None,
        help="Path to Codex home. Defaults to CODEX_HOME or ~/.codex.",
    )
    args = parser.parse_args()
    if args.codex_home:
        configure_paths(args.codex_home)
    RECOVERY_DIR.mkdir(parents=True, exist_ok=True)
    with LOCK_FILE.open("a+") as lock_handle:
        if fcntl is not None:
            try:
                fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 0
        try:
            return run_recovery(args.reason)
        except Exception as error:
            payload = {
                "checked_at": utc_now(),
                "reason": args.reason,
                "status": "exception",
                "error": "{}: {}".format(type(error).__name__, error),
            }
            atomic_json_write(STATUS_FILE, payload)
            append_log(payload)
            notify("自动恢复发生异常，现场已保留")
            return 4


if __name__ == "__main__":
    sys.exit(main())

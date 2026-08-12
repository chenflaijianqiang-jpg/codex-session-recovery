# Codex Session Recovery

A conservative local recovery tool for rebuilding Codex desktop session entries, project mappings, and sidebar thread order after account switches, provider changes, app restarts, or project folder moves.

It repairs:

- rollout file to `state_5.sqlite` thread index links
- stale model provider bindings
- local project assignments
- sidebar project thread ordering
- relocated project paths

## Safety

The tool is intentionally cautious:

- It never deletes rollout session files.
- It checks SQLite integrity before writing.
- It backs up SQLite before database repair.
- It backs up `.codex-global-state.json` before project state repair.
- It preserves archived sessions and internal agent threads.

Do not commit real Codex state files to GitHub. They may contain private prompts, paths, project names, and metadata.

## Install

From a local checkout:

```bash
python3 -m pip install -e .
```

## Usage

Run a repair:

```bash
codex-session-recovery rebuild --reason manual
```

Use a custom Codex home:

```bash
codex-session-recovery --codex-home ~/.codex rebuild --reason manual
```

Print latest status:

```bash
codex-session-recovery status
```

Restart the desktop client only when recovery reports that a restart is required:

```bash
codex-session-recovery rebuild --restart-if-required
```

## Project Relocations

If project folders moved, create:

```text
~/.codex/session-recovery/project-relocations.json
```

Example:

```json
{
  "relocations": [
    {
      "old": "/Users/alice/Desktop/Old Project",
      "new": "/Volumes/Work/Projects/Old Project"
    }
  ]
}
```

The destination must exist before the rule is applied.

## Platform Support

| Platform | Core repair | Automatic client restart |
| --- | --- | --- |
| macOS | Yes | Yes |
| Linux | Yes | Manual in v0.1 |
| Windows | Yes | Manual in v0.1 |

## Codex Skill

The `skills/rebuild-session-entries` directory contains a Codex skill wrapper. Install it into your Codex skills directory and keep the CLI installed:

```bash
mkdir -p ~/.codex/skills
cp -R skills/rebuild-session-entries ~/.codex/skills/
```

The skill runs:

```bash
codex-session-recovery rebuild --reason skill-invocation
```

## Status Fields

Important fields in `~/.codex/session-recovery/latest.json`:

- `status`: must be `ok`
- `unresolved_after`: must be empty
- `session_file_count`: number of rollout files found
- `thread_rows_after`: number of indexed SQLite threads after repair
- `project_assignment_status`: `ok` or `repaired`
- `sidebar_order_status`: `ok` or `repaired`
- `restart_required`: whether the client should be restarted
- `restart_reason`: why a restart is required

## Development

Run tests:

```bash
python3 -m pytest
```

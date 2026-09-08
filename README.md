# Codex Session Recovery

> 中文优先说明；English version follows below.

一个保守、安全的本地恢复工具，用来重建 Codex / ChatGPT 桌面端的本地会话索引、项目映射和项目侧栏聊天顺序。

当你遇到这些情况时，可以使用它：

- 切换账号、API 或模型提供方后，本地历史会话不显示
- 客户端重启后，只恢复了部分对话
- 项目列表里显示“没有聊天”
- 项目文件夹搬家后，旧会话没有映射到新项目
- `state_5.sqlite` 索引和 rollout 会话文件断链

它会修复：

- rollout 会话文件与 `state_5.sqlite` 线程索引的关联
- 旧 provider 历史消息到当前 provider 的安全兼容迁移
- 旧模型提供方到当前模型提供方的绑定
- 本地项目与会话的映射关系
- 项目侧栏展开时读取的聊天排序
- 项目目录迁移后的旧路径

## 安全原则

这个工具默认非常谨慎：

- 永不删除 rollout 会话文件
- 写入前检查 SQLite 完整性
- 修改数据库前自动备份 SQLite
- 修改 rollout 前逐文件备份、原子替换并重新审计
- 遇到未知历史格式或有效工具输出时阻止迁移，不猜测、不丢弃
- 当前自动格式转换只支持迁移到内置 `openai` provider；同一自定义 provider 的历史保持不变，其他迁移方向会停止并报告
- 修改 `.codex-global-state.json` 前自动备份全局状态
- 保留归档会话和内部 agent 线程，不把它们误显示为普通聊天

请不要把真实的 Codex 状态文件提交到 GitHub。它们可能包含私人提示词、本地路径、项目名和元数据。

## 安装

在本地仓库目录执行：

```bash
python3 -m pip install -e .
```

## 使用

执行恢复：

```bash
codex-session-recovery rebuild --reason manual
```

指定 Codex home：

```bash
codex-session-recovery --codex-home ~/.codex rebuild --reason manual
```

查看最近一次恢复状态：

```bash
codex-session-recovery status
```

只有在恢复结果明确要求重启时才重启客户端：

```bash
codex-session-recovery rebuild --restart-if-required
```

## 项目路径迁移

如果项目文件夹搬家了，创建：

```text
~/.codex/session-recovery/project-relocations.json
```

示例：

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

目标目录必须已经存在，迁移规则才会生效。

## 平台支持

| 系统 | 架构 | 核心修复 | 新 PID 自动扫描 | 自动重启客户端 |
| --- | --- | --- | --- | --- |
| macOS | Apple Silicon | 支持 | `monitor.zsh` | 支持 |
| macOS | Intel | 支持，同一安装包 | `monitor.zsh` | 支持 |
| Windows | x64 | 支持 | `monitor.ps1` | v0.2.1 支持 |
| Windows | ARM64 | 代码兼容，未实机验证 | 已提供 | 已提供 |
| Linux | x64/ARM64 | 支持 | 未提供 | 手动 |

Apple Silicon 和 Intel Mac 使用同一个 `codex_session_recovery-0.2.1-py3-none-any.whl`，不需要区分下载包。详细版本区别见 [`RELEASE_NOTES-v0.2.1.md`](RELEASE_NOTES-v0.2.1.md)。

## Codex Skill

2026-09-08 起，恢复能力分为两个明确版本：需要 provider 迁移和恢复前备份时使用完整版 `$rebuild-session-entries`；只需本地索引、项目和侧栏映射时使用不创建备份的 `$rebuild-session-entries-lite`。可分发源码快照位于 `skill-snapshots/2026-09-08/`，详见 [`RELEASE_NOTES-skills-2026.09.08.md`](RELEASE_NOTES-skills-2026.09.08.md)。

`skills/rebuild-session-entries` 目录里包含 Codex skill 包装层。安装 CLI 后，可以把 skill 复制到 Codex skills 目录：

```bash
mkdir -p ~/.codex/skills
cp -R skills/rebuild-session-entries ~/.codex/skills/
```

Skill 内部会执行：

```bash
codex-session-recovery rebuild --reason skill-invocation
```

该 Skill 在 `agents/openai.yaml` 中设置了 `allow_implicit_invocation: false`：普通任务、状态查询或仅仅发现历史缺失都不会自动扫描。只有显式调用 Skill，或 macOS/Windows 客户端出现新的进程 PID 时，才允许启动恢复。

macOS 监控是 `skills/rebuild-session-entries/scripts/monitor.zsh`，可配置为用户 LaunchAgent。Windows 监控是同目录的 `monitor.ps1`，可配置为登录时启动的计划任务。两者都会记录上一次客户端 PID，同一进程不会重复扫描；它们不会使用 `agent-start`、客户端关闭或普通任务作为触发条件。

## 状态字段

`~/.codex/session-recovery/latest.json` 里的关键字段：

- `status`：必须是 `ok`
- `unresolved_after`：必须为空
- `session_file_count`：找到的 rollout 文件数
- `thread_rows_after`：修复后的 SQLite 线程数
- `provider_history_audited_count`：已审计历史格式的 rollout 数
- `provider_history_migrated_count`：安全迁移的历史数
- `provider_migration_blocked_count`：因未知或有价值内容而停止迁移的历史数，必须为 `0` 才算完整恢复
- `project_assignment_status`：`ok` 或 `repaired`
- `sidebar_order_status`：`ok` 或 `repaired`
- `restart_required`：是否需要重启客户端
- `restart_reason`：为什么需要重启

## English

A conservative local recovery tool for rebuilding Codex desktop session entries, project mappings, and sidebar thread order after account switches, provider changes, app restarts, or project folder moves.

It repairs:

- rollout file to `state_5.sqlite` thread index links
- provider-specific rollout history migration before provider rebinding
- stale model provider bindings
- local project assignments
- sidebar project thread ordering
- relocated project paths

## Safety

The tool is intentionally cautious:

- It never deletes rollout session files.
- It checks SQLite integrity before writing.
- It backs up SQLite before database repair.
- It backs up, atomically rewrites, and re-audits every migrated rollout.
- It blocks unknown formats and meaningful tool output instead of guessing or discarding data.
- Automatic format conversion currently targets only the built-in `openai` provider; same-provider custom history stays unchanged and other migration directions are blocked.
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

| Platform | Architecture | Core repair | New-PID scan | Automatic restart |
| --- | --- | --- | --- | --- |
| macOS | Apple Silicon | Yes | `monitor.zsh` | Yes |
| macOS | Intel | Yes, same package | `monitor.zsh` | Yes |
| Windows | x64 | Yes | `monitor.ps1` | Yes in v0.2.1 |
| Windows | ARM64 | Code-compatible, not hardware-verified | Included | Included |
| Linux | x64/ARM64 | Yes | Not included | Manual |

Apple Silicon and Intel Macs use the same `codex_session_recovery-0.2.1-py3-none-any.whl`; no architecture-specific download is required. See [`RELEASE_NOTES-v0.2.1.md`](RELEASE_NOTES-v0.2.1.md) for version and package distinctions.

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

The bundled Skill is explicit-only (`allow_implicit_invocation: false`). Ordinary tasks and read-only status checks do not scan. The macOS `monitor.zsh` and Windows `monitor.ps1` trigger only when a new ChatGPT or Codex client process PID appears.

## Status Fields

Important fields in `~/.codex/session-recovery/latest.json`:

- `status`: must be `ok`
- `unresolved_after`: must be empty
- `session_file_count`: number of rollout files found
- `thread_rows_after`: number of indexed SQLite threads after repair
- `provider_history_audited_count`: rollout histories audited for compatibility
- `provider_history_migrated_count`: histories migrated with deterministic fixes
- `provider_migration_blocked_count`: histories blocked to preserve unknown or meaningful content
- `project_assignment_status`: `ok` or `repaired`
- `sidebar_order_status`: `ok` or `repaired`
- `restart_required`: whether the client should be restarted
- `restart_reason`: why a restart is required

## Development

Run tests:

```bash
python3 -m pytest
```

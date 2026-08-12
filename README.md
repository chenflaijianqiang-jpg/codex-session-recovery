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
- 旧模型提供方到当前模型提供方的绑定
- 本地项目与会话的映射关系
- 项目侧栏展开时读取的聊天排序
- 项目目录迁移后的旧路径

## 安全原则

这个工具默认非常谨慎：

- 永不删除 rollout 会话文件
- 写入前检查 SQLite 完整性
- 修改数据库前自动备份 SQLite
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

| 系统 | 核心修复 | 自动重启客户端 |
| --- | --- | --- |
| macOS | 支持 | 支持 |
| Linux | 支持 | v0.1 手动 |
| Windows | 支持 | v0.1 手动 |

## Codex Skill

`skills/rebuild-session-entries` 目录里包含 Codex skill 包装层。安装 CLI 后，可以把 skill 复制到 Codex skills 目录：

```bash
mkdir -p ~/.codex/skills
cp -R skills/rebuild-session-entries ~/.codex/skills/
```

Skill 内部会执行：

```bash
codex-session-recovery rebuild --reason skill-invocation
```

## 状态字段

`~/.codex/session-recovery/latest.json` 里的关键字段：

- `status`：必须是 `ok`
- `unresolved_after`：必须为空
- `session_file_count`：找到的 rollout 文件数
- `thread_rows_after`：修复后的 SQLite 线程数
- `project_assignment_status`：`ok` 或 `repaired`
- `sidebar_order_status`：`ok` 或 `repaired`
- `restart_required`：是否需要重启客户端
- `restart_reason`：为什么需要重启

## English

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

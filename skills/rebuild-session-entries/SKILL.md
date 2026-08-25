---
name: rebuild-session-entries
description: Explicitly rebuild local Codex conversation entries, provider-compatible history, and project links. Use only when the user explicitly invokes $rebuild-session-entries or asks to run this Skill; never invoke it automatically at ordinary task start or merely because history is missing.
---

# 重建会话条目

恢复本地 Codex 会话的五层关联：rollout 文件与 `state_5.sqlite` 索引、旧提供方历史消息与当前提供方输入格式、旧模型提供方与当前提供方、会话与本地项目文件夹、项目侧栏展开时读取的聊天顺序。

## 调用边界

- 本 Skill 仅限用户明确调用。普通新任务、只读状态查询、provider 变化、会话缺失或 `latest.json` 异常都不能自动触发执行。
- 客户端重启时的 `client-start` 自动恢复由后台监控负责：macOS 使用 `monitor.zsh`，Windows 使用 `monitor.ps1`；不要在任务开头重复运行。
- 如果用户只要求诊断或报告，先只读核对。

## 执行恢复

1. 直接运行核心脚本，不要只保存摘要：

```bash
codex-session-recovery rebuild --reason skill-invocation
```

2. 读取 `~/.codex/session-recovery/latest.json`，至少核对：

- `status` 必须是 `ok`。
- `unresolved_after` 必须为空。
- `session_file_count` 与 `thread_rows_after` 应一致。
- `provider_rebinding_count` 表示重新绑定到当前提供方的会话数。
- `provider_history_audited_count` 表示已审计历史格式的 rollout 数。
- `provider_history_migrated_count` 表示已完成兼容迁移的会话数。
- `provider_migration_blocked_count` 必须为 `0`；否则不能强行重绑或声称全部恢复。
- `project_assignment_status` 必须是 `ok` 或 `repaired`。
- `project_assignment_count_after` 表示已建立的项目会话映射总数。
- `sidebar_order_status` 必须是 `ok` 或 `repaired`，它表示项目展开列表所需的聊天顺序已经写入全局状态。
- `restart_required` 为 `true` 时才安排客户端安全重启；否则不要为了项目映射变化重启。

3. 使用客户端任务工具核验最近任务。若可用，调用 `list_threads` 和 `list_projects`；不要把最多 50 条的客户端列表误当成本地会话总数。

## 处理客户端缓存

优先一次性直接恢复，不要先回复“需要重启后才可能显示”。核心脚本会同时修复 `thread-project-assignments` 和 `sidebar-project-thread-orders`，项目侧栏通常可直接映射出来。

只有 `latest.json` 中 `restart_required` 是 `true` 时，才安排一次安全重启：

```bash
codex-session-recovery restart-client
```

辅助脚本会等待 8 秒，正常终止客户端，在客户端关闭状态下再次重建映射，然后重新打开 ChatGPT。安排后简短告知用户客户端将自动重启，并说明 `restart_reason`。

若 `restart_required` 不是 `true`，不要重启客户端；直接报告已经落盘修复和核验的结果。

## 恢复边界

- 永不删除 rollout 会话文件。
- 任何提供方重绑前必须先审计 rollout 历史格式；未知 ID、有效工具输出或迁移校验失败必须阻止该会话重绑。
- 仅允许确定性修复：`resp_*_msg` 转为 `msg_*`，`ctc_*` 转为 `fc_*`，以及成对移除工具名为空且输出明确以 `unsupported call:` 开头的失败调用。
- 上述格式转换仅用于迁移到内置 `openai` provider；同一自定义 provider 不改写，其他迁移方向列入 `provider_migration_blocked`。
- rollout 修改前逐文件备份并生成 `manifest.json`，使用原子替换写入，随后再次审计。
- 修改数据库前保留 `pre-repair-*.sqlite` 备份。
- 修改全局项目状态前保留 `pre-project-repair-*.json` 备份。
- 只把未归档的顶层用户会话放进项目侧栏；保留归档状态，不把子代理内部会话显示为普通聊天。
- 根据 `.codex-global-state.json` 中本地项目的 `rootPaths` 与线程 `cwd` 重建项目关联。
- 补齐 `sidebar-project-thread-orders` 时保留客户端尚未入库的 `client-new-thread:*` 占位项，不覆盖用户已有的新建会话占位。
- 若数据库完整性检查失败，停止写入、保留现场并准确报告，不能声称恢复完成。

## 报告结果

尽量一轮内完成恢复、核验、必要时重启安排。只报告实际核验结果，包括会话文件数、索引数、恢复或重新绑定数、项目映射数、侧栏顺序状态、是否需要重启和未解决数。避免把中间排查过程拆成多轮反馈；不要只说“已保存恢复点”或让用户重复描述问题。

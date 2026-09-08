---
name: rebuild-session-entries
description: Explicitly rebuild local Codex conversation entries, provider-compatible history, and project links. Use only when the user explicitly invokes $rebuild-session-entries or explicitly asks to run the “重建会话条目” Skill; never invoke it automatically at ordinary task start or merely because history is missing.
---

# 重建会话条目

这是保留的完整恢复版本。若只需要本地索引、项目和侧栏映射且不希望生成任何备份，请改用 `$rebuild-session-entries-lite`。

恢复本地 Codex 会话的五层关联：rollout 文件与 `state_5.sqlite` 索引、旧提供方历史消息与当前提供方输入格式、旧模型提供方与当前提供方、会话与本地项目文件夹、项目侧栏展开时读取的聊天顺序。

## 调用边界

- 本 Skill 仅限用户明确调用。普通新任务、只读状态查询、账号/provider 变化、会话缺失或 `latest.json` 异常都不能自动触发执行。
- 客户端重启时的 `client-start` 轻量映射恢复由 `$rebuild-session-entries-lite` 监控负责，不要在任务开头运行本完整版。
- 如果用户只要求诊断或报告，先只读核对；只有用户明确要求运行本 Skill 时才执行以下恢复步骤。

## 日常安全切换 provider

日常切换不需要执行本 Skill，也不应触发会话迁移。保持所有仍可能打开旧任务的 `[model_providers.<id>]` 定义长期存在，只修改顶层默认 provider 和对应模型：

```bash
# 使用 OpenAI 作为新任务默认值
python3 "${CODEX_HOME:-$HOME/.codex}/skills/rebuild-session-entries/scripts/switch_model_provider.py" \
  --provider openai --model gpt-6-astra --reasoning-effort ultra

# 使用已注册的旧 custom API 作为新任务默认值
python3 "${CODEX_HOME:-$HOME/.codex}/skills/rebuild-session-entries/scripts/switch_model_provider.py" \
  --provider custom --model gpt-5.5 --reasoning-effort high
```

切换工具在写入前确认 provider 已注册；未知 provider 会拒绝执行。它只原子更新 `config.toml` 顶层默认项，不修改任何 rollout、SQLite、项目映射或备份。旧任务继续使用各自记录的 provider。

## 执行恢复

1. 直接运行核心脚本，不要只保存摘要：

```bash
python3 "${CODEX_HOME:-$HOME/.codex}/skills/rebuild-session-entries/scripts/rebuild_session_entries.py" --reason skill-invocation
```

2. 读取 `${CODEX_HOME:-$HOME/.codex}/session-recovery/latest.json`，至少核对：

- `status` 必须是 `ok`。
- `unresolved_after` 必须为空。
- `session_file_count` 与 `thread_rows_after` 应一致。
- `provider_rebinding_count` 表示重新绑定到当前提供方的会话数。
- `provider_bindings_preserved_count` 表示因原 provider 仍在配置中而原样保留的会话数；切换默认 provider 不应改写这些历史。
- `provider_history_audited_count` 表示已审计历史格式的 rollout 数。
- `provider_history_migrated_count` 表示已完成兼容迁移的会话数；`provider_history_backup_dir` 必须指向迁移前备份和清单。
- `provider_history_backups_pruned_count` 表示新备份和迁移全部校验成功后清理的旧迁移备份数。本机配置为只保留最新 1 份；失败或阻塞时不得清理旧备份。
- `removed_duplicate_thread_row_count` 表示已移除的数据库幽灵别名数。只有某行指向的 rollout 内部 `session_meta.id` 明确属于另一个已存在任务时才能移除索引行；rollout 文件本身必须保留。
- 大体积 provider 历史备份必须写到 `session-recovery/storage.json` 配置的 `primary_backup_root/provider-history-migrations`；外挂盘不可用时在改写前停止，不得回退到本地系统盘。
- `provider_migration_blocked_count` 必须为 `0`。若非零，读取 `provider_migration_blocked`，不要把被阻止的会话强行重绑，也不能声称全部恢复完成。
- `project_assignment_status` 必须是 `ok` 或 `repaired`。
- `project_assignment_count_after` 表示已建立的项目会话映射总数。
- `sidebar_order_status` 必须是 `ok` 或 `repaired`，它表示项目展开列表所需的聊天顺序已经写入全局状态。
- `restart_required` 为 `true` 时才安排客户端安全重启；否则不要为了项目映射变化重启。

3. 使用客户端任务工具核验最近任务。若可用，调用 `list_threads` 和 `list_projects`；不要把最多 50 条的客户端列表误当成本地会话总数。

## 处理客户端缓存

优先一次性直接恢复，不要先回复“需要重启后才可能显示”。核心脚本会同时修复 `thread-project-assignments` 和 `sidebar-project-thread-orders`，项目侧栏通常可直接映射出来。

只有 `latest.json` 中 `restart_required` 是 `true` 时，才安排一次安全重启：

```bash
nohup /bin/zsh "${CODEX_HOME:-$HOME/.codex}/skills/rebuild-session-entries/scripts/restart_after_full_restore.zsh" \
  >"${CODEX_HOME:-$HOME/.codex}/session-recovery/skill-restart.log" 2>&1 &
```

上述辅助脚本仅用于 macOS：它会等待 8 秒，正常终止客户端，在关闭状态下再次重建映射，然后重新打开 ChatGPT。Windows 上若 `restart_required=true`，报告原因并请用户正常重开客户端。

若 `restart_required` 不是 `true`，不要重启客户端；直接报告已经落盘修复和核验的结果。

## 恢复边界

- 永不删除 rollout 会话文件。
- 识别会话时以 rollout 内部 `session_meta.id` 为准，不把文件名后面误追加的第二个 UUID 当成新任务；同 ID 有多份活动 rollout 时优先保留内容更完整的一份作为索引来源，并报告重复文件但不删除它们。
- 任何提供方重绑前必须先审计对应 rollout 的历史消息格式，不能只更新数据库里的 `model_provider`。
- 配置文件中仍然存在的 provider 视为可用历史提供方：即使当前默认 provider 已切换，也必须保留对应 rollout 与数据库绑定，不做批量迁移。只有记录的 provider 已不在配置中时，才允许审计后迁移到当前 provider。
- 对已知且确定的兼容问题可自动迁移：把 `resp_*_msg` 规范为 `msg_*`；把旧提供方产生、工具名为空且输出明确为 `unsupported call` 的失败调用及其输出成对移除。
- 不猜测空工具名，不丢弃有有效输出的工具调用。遇到未知 ID 格式、有效输出配对异常或迁移校验失败时，把会话列入 `provider_migration_blocked` 并停止该会话的提供方重绑。
- 修改 rollout 前，在 `storage.json` 配置的外挂根目录下逐文件备份并生成 `manifest.json`；实际目录以 `provider_history_backup_dir` 为准。本机仅保留状态、数据库与小型修复备份，不保留整批 rollout 的重复副本；写入必须使用临时文件原子替换，迁移后再次审计。
- `storage.json` 的 `provider_history_backup_retention` 控制整批 provider 历史备份保留数。本机设为 `1`：只有新批次全部迁移并通过后置审计后，才删除更旧且名称严格匹配 `pre-provider-history-migration-*` 的目录；不删除其他目录，也不删除任何 rollout 会话文件。
- 修改数据库前保留 `pre-repair-*.sqlite` 备份。
- 修改全局项目状态前保留 `pre-project-repair-*.json` 备份。
- 只把未归档的顶层用户会话放进项目侧栏；保留归档状态，不把子代理内部会话显示为普通聊天。
- 根据 `.codex-global-state.json` 中本地项目的 `rootPaths` 与线程 `cwd` 重建项目关联。
- 补齐 `sidebar-project-thread-orders` 时保留客户端尚未入库的 `client-new-thread:*` 占位项，不覆盖用户已有的新建会话占位。
- 若数据库完整性检查失败，停止写入、保留现场并准确报告，不能声称恢复完成。

## 报告结果

尽量一轮内完成恢复、核验、必要时重启安排。只报告实际核验结果，包括会话文件数、索引数、历史格式审计与迁移数、被阻止数、重新绑定数、项目映射数、侧栏顺序状态、是否需要重启和未解决数。避免把中间排查过程拆成多轮反馈；不要只说“已保存恢复点”或让用户重复描述问题。

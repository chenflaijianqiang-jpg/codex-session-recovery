---
name: rebuild-session-entries-lite
description: Lightweight local-only Codex conversation mapping repair. Use when the user explicitly invokes $rebuild-session-entries-lite or when the client-start monitor calls its script; repairs rollout-to-SQLite links, project assignments, sidebar order, and configured path relocations without provider migration or backup creation.
---

# 重建会话条目（轻量化）

这是 `$rebuild-session-entries` 的轻量化版本，只修复本地映射，不创建备份副本，不迁移或重绑模型提供方。

## 与原版的边界

- 保留原版 `$rebuild-session-entries`，需要完整恢复、provider 历史兼容迁移或 provider 重绑时使用原版。
- 本版本只处理 rollout 文件与 `state_5.sqlite` 条目、本地项目归属、项目侧栏顺序，以及已经配置好的项目路径迁移。
- 不审计或改写 rollout 中的 provider 历史格式。
- 不修改已有会话的 `model_provider`。
- 不创建 `pre-repair-*.sqlite`、`pre-project-*.json`、`known-good-state.sqlite` 或 provider 历史备份。
- 不触发外挂盘备份。
- 不要求或安排客户端重启，结果固定为 `restart_required: false`。

## 调用边界

- 用户可以明确调用 `$rebuild-session-entries-lite`。
- 客户端真正启动并出现新的客户端进程时，后台 `client-start` 监控可以运行一次本版本。
- 普通新任务、会话缺失、配置报错或 `latest*.json` 异常本身都不能触发重复运行。
- 只读状态查询只检查文件、数据库和客户端任务列表，不执行修复。

## 执行轻量修复

运行独立入口：

```bash
python3 "${CODEX_HOME:-$HOME/.codex}/skills/rebuild-session-entries-lite/scripts/rebuild_session_entries_lite.py" --reason skill-invocation
```

脚本会调用保留的原版核心代码，但强制使用 `mapping-only` 模式。不要把它替换为原版的默认 `full` 模式。

## 核验结果

读取 `${CODEX_HOME:-$HOME/.codex}/session-recovery/latest-lite.json`，至少确认：

- `mode` 是 `mapping-only`。
- `status` 是 `ok`。
- `database_integrity` 和 `database_integrity_after` 都是 `ok`。
- `unresolved_after` 为空。
- `provider_rebinding_count` 是 `0`。
- `provider_history_audited_count` 和 `provider_history_migrated_count` 都是 `0`。
- `project_assignment_status` 是 `ok` 或 `repaired`。
- `sidebar_order_status` 是 `ok` 或 `repaired`。
- `restart_required` 是 `false`。

正常运行只允许在 `session-recovery` 中生成或更新以下轻量文件：

- `latest-lite.json`
- `recovery-lite.log.jsonl`
- `recovery-lite.lock`

SQLite 自身可能短暂创建 journal/WAL 工作文件；它们不是备份，数据库关闭后由 SQLite 管理。

## 安全边界

- 永不删除 rollout 会话文件。
- 写数据库前后都运行完整性检查；前置检查失败时停止，后置检查失败时回滚本次 SQLite 事务。
- 不读取旧数据库备份来回填条目；缺失条目直接由现有 rollout 的元数据重建。
- 全局项目状态采用临时文件原子替换，不留下旧文件副本。
- 不把子代理内部会话显示为普通项目聊天；保留归档状态。
- 不把 Lite 成功等同于 provider 配置已经修好；provider 报错应另行只读诊断，只有用户明确调用原版时才进入完整恢复。

## 报告结果

只报告实际核验到的会话文件数、索引数、补回数、路径修复数、项目映射状态、侧栏顺序状态和未解决数，并明确说明本次没有生成备份、没有修改 provider、没有触发外挂盘备份、无需重启。

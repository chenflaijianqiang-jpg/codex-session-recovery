# 重建会话条目双 Skill 版本（2026-09-08）

本版本同时发布两个相互独立、用途不同的 Codex Skill。

## 下载选择

- `rebuild-session-entries-full-20260908.zip`：完整恢复版。用于会话索引、项目映射、provider 历史兼容迁移与 provider 重绑。修改前按规则创建备份，只能由用户明确调用 `$rebuild-session-entries`。
- `rebuild-session-entries-lite-20260908.zip`：轻量映射版。只修复 rollout、SQLite 索引、项目归属、侧栏顺序和已配置的路径迁移；不修改 provider、不创建备份、不要求重启。调用名为 `$rebuild-session-entries-lite`。

## 触发边界

- 普通新任务不运行任何恢复扫描。
- 完整版仅允许用户明确调用。
- 客户端真正重启并出现新 PID 时，后台监控每次只调用一次轻量版。
- 配置报错、会话消失或 `latest*.json` 异常本身只授权只读诊断，不自动修复。

## 安装

解压后将 Skill 文件夹放入 Codex skills 目录：

- macOS/Linux：`${CODEX_HOME:-$HOME/.codex}/skills/`
- Windows：`%USERPROFILE%\.codex\skills\`（设置了 `CODEX_HOME` 时使用该目录）

两个包都是纯 Python/Markdown，不包含 CPU 架构相关的原生扩展。轻量版内置 mapping-only 核心，即使不安装完整版也可单独使用。

## 平台说明

- 恢复核心和文件锁已适配 macOS 与 Windows。
- macOS 的完整恢复包含客户端重启辅助脚本。
- Windows 若完整恢复结果显示 `restart_required=true`，请正常关闭并重开客户端。
- GitHub Actions 分别在 macOS Apple Silicon、macOS Intel 和 Windows x64 执行源码快照测试。Windows ARM64 仅做纯 Python 兼容性判断，未实机验证。

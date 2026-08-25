# Codex Session Recovery v0.2.1

## 下载文件怎么选

- `codex_session_recovery-0.2.1-py3-none-any.whl`：推荐安装包。macOS Apple Silicon、macOS Intel 和 Windows 共用同一个文件。
- `codex_session_recovery-0.2.1.tar.gz`：完整源码包，包含核心程序、Skill、macOS `monitor.zsh` 和 Windows `monitor.ps1`。

不需要下载单独的 `mac-arm64` 或 `mac-intel` 文件。本项目是纯 Python，不包含依赖 CPU 架构的原生扩展。

## 版本区别

| 版本 | macOS Apple Silicon | macOS Intel | Windows |
| --- | --- | --- | --- |
| v0.2.0 | 完整支持 | 完整支持 | 手动运行核心恢复，手动重启 |
| v0.2.1 | 完整支持 | 完整支持 | 新增 PowerShell 重启监控和自动重启 |

## 触发边界

两个平台都只允许以下入口执行恢复扫描：

1. 用户明确调用 `$rebuild-session-entries`；
2. 后台监控检测到 ChatGPT/Codex 客户端出现新的进程 PID。

普通任务、客户端关闭、状态查询和 `agent-start` 不会触发扫描。

## Windows 说明

- 支持通过 PowerShell 检测 `ChatGPT` 或 `Codex` 进程。
- 重启时优先使用当前进程的可执行路径；无法读取路径时使用 Windows 开始菜单 App ID。
- 找不到应用或启动失败会返回非零状态，并写入 `~/.codex/session-recovery/restart.log`，不会假装成功。
- GitHub Actions 使用 Windows x64 Runner 验证；Windows ARM64 尚未标记为实机验证。

## macOS 说明

- Apple Silicon 与 Intel 使用同一个 `py3-none-any` wheel。
- GitHub Actions 分别使用 Apple Silicon 和 Intel Runner 验证。
- 重启监控继续使用 `monitor.zsh`，客户端重启使用系统 AppleScript。

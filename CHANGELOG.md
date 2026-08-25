# Changelog

## 0.2.1 - 2026-08-25

- Add Windows PowerShell monitoring that triggers only for a new ChatGPT or Codex process PID.
- Add Windows safe restart using the detected executable path or Start Menu App ID.
- Test macOS Apple Silicon, macOS Intel, and Windows x64 separately in GitHub Actions.
- Document that Apple Silicon and Intel Macs use the same architecture-independent wheel.
- Add version-specific package notes so v0.2.0 and v0.2.1 remain clearly distinguishable.

## 0.2.0 - 2026-08-25

- Audit and safely migrate provider-specific rollout history before database rebinding.
- Back up every migrated rollout and verify it after atomic replacement.
- Block unknown or meaningful history instead of guessing or discarding content.
- Limit automatic history normalization to migrations targeting the built-in OpenAI provider.
- Make the bundled Skill explicit-only with `allow_implicit_invocation: false`.
- Add a macOS restart-only monitor that triggers recovery only for a new client process.

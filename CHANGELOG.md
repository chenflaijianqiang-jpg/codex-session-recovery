# Changelog

## 0.2.0 - 2026-08-25

- Audit and safely migrate provider-specific rollout history before database rebinding.
- Back up every migrated rollout and verify it after atomic replacement.
- Block unknown or meaningful history instead of guessing or discarding content.
- Limit automatic history normalization to migrations targeting the built-in OpenAI provider.
- Make the bundled Skill explicit-only with `allow_implicit_invocation: false`.
- Add a macOS restart-only monitor that triggers recovery only for a new client process.

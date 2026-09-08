#!/bin/zsh

set -u

codex_home="${CODEX_HOME:-$HOME/.codex}"

/bin/sleep 8

client_pids=("${(@f)$(/usr/bin/pgrep -f '^/Applications/(ChatGPT\.app/Contents/MacOS/ChatGPT|Codex\.app/Contents/MacOS/Codex)$' 2>/dev/null)}")
for client_pid in "${client_pids[@]}"; do
  if [[ -n "$client_pid" ]]; then
    /bin/kill -TERM "$client_pid" 2>/dev/null || true
  fi
done

for attempt in {1..50}; do
  if ! /usr/bin/pgrep -f '^/Applications/(ChatGPT\.app/Contents/MacOS/ChatGPT|Codex\.app/Contents/MacOS/Codex)$' >/dev/null 2>&1; then
    break
  fi
  /bin/sleep 0.2
done

python3 "$codex_home/skills/rebuild-session-entries/scripts/rebuild_session_entries.py" --reason stopped-client-skill-restore
/usr/bin/open -a ChatGPT

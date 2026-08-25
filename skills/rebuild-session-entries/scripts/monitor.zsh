#!/bin/zsh

# Restart-only monitor: a normal task must never trigger a recovery scan.
set -u

recovery_command="${CODEX_RECOVERY_COMMAND:-codex-session-recovery}"
codex_home="${CODEX_HOME:-${HOME}/.codex}"
client_pid_file="${CODEX_RECOVERY_CLIENT_PID_FILE:-${codex_home}/session-recovery/last-client.pid}"
start_delay="${CODEX_RECOVERY_START_DELAY:-4}"
monitor_once="${CODEX_RECOVERY_MONITOR_ONCE:-0}"

client_pid() {
  if [[ -n "${CODEX_RECOVERY_FIXED_CLIENT_PID+x}" ]]; then
    print -r -- "$CODEX_RECOVERY_FIXED_CLIENT_PID"
    return 0
  fi
  /bin/ps -axo pid=,args= | /usr/bin/awk '
    $2 == "/Applications/ChatGPT.app/Contents/MacOS/ChatGPT" ||
    $2 == "/Applications/Codex.app/Contents/MacOS/Codex" { print $1; exit }
  '
}

record_client_pid() {
  /bin/mkdir -p "${client_pid_file:h}"
  temp_file="${client_pid_file}.tmp.$$"
  print -r -- "$1" > "$temp_file"
  /bin/mv -f "$temp_file" "$client_pid_file"
}

process_client_start() {
  current_pid="$(client_pid)"
  [[ -n "$current_pid" ]] || return 0
  recorded_pid=""
  [[ -r "$client_pid_file" ]] && recorded_pid="$(/bin/cat "$client_pid_file" 2>/dev/null)"
  [[ "$current_pid" != "$recorded_pid" ]] || return 0
  /bin/sleep "$start_delay"
  [[ "$(client_pid)" == "$current_pid" ]] || return 0
  "$recovery_command" --codex-home "$codex_home" rebuild --reason client-start
  recovery_status=$?
  record_client_pid "$current_pid"
  return "$recovery_status"
}

while true; do
  process_client_start || true
  [[ "$monitor_once" == "1" ]] && break
  /bin/sleep 5
done

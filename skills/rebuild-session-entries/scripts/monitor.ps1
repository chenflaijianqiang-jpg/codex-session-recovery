$ErrorActionPreference = 'Stop'

$RecoveryCommand = if ($env:CODEX_RECOVERY_COMMAND) {
    $env:CODEX_RECOVERY_COMMAND
} else {
    'codex-session-recovery'
}
$CodexHome = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $HOME '.codex' }
$ClientPidFile = if ($env:CODEX_RECOVERY_CLIENT_PID_FILE) {
    $env:CODEX_RECOVERY_CLIENT_PID_FILE
} else {
    Join-Path $CodexHome 'session-recovery\last-client.pid'
}
$StartDelay = if ($env:CODEX_RECOVERY_START_DELAY) {
    [double]$env:CODEX_RECOVERY_START_DELAY
} else {
    4
}
$MonitorOnce = $env:CODEX_RECOVERY_MONITOR_ONCE -eq '1'

function Get-ClientPid {
    if ($null -ne $env:CODEX_RECOVERY_FIXED_CLIENT_PID) {
        return $env:CODEX_RECOVERY_FIXED_CLIENT_PID
    }
    $process = Get-Process -Name ChatGPT,Codex -ErrorAction SilentlyContinue |
        Sort-Object Id |
        Select-Object -First 1
    if ($null -eq $process) { return $null }
    return [string]$process.Id
}

function Set-RecordedClientPid([string]$PidValue) {
    $directory = Split-Path -Parent $ClientPidFile
    New-Item -ItemType Directory -Path $directory -Force | Out-Null
    $temporary = "$ClientPidFile.tmp.$PID"
    [System.IO.File]::WriteAllText($temporary, "$PidValue`n")
    Move-Item -LiteralPath $temporary -Destination $ClientPidFile -Force
}

function Invoke-ClientStartRecovery {
    $currentPid = Get-ClientPid
    if (-not $currentPid) { return }
    $recordedPid = if (Test-Path -LiteralPath $ClientPidFile) {
        (Get-Content -LiteralPath $ClientPidFile -Raw).Trim()
    } else {
        ''
    }
    if ($currentPid -eq $recordedPid) { return }
    if ($StartDelay -gt 0) { Start-Sleep -Milliseconds ([int]($StartDelay * 1000)) }
    if ((Get-ClientPid) -ne $currentPid) { return }
    & $RecoveryCommand --codex-home $CodexHome rebuild --reason client-start
    Set-RecordedClientPid $currentPid
}

do {
    try { Invoke-ClientStartRecovery } catch { Write-Warning $_ }
    if (-not $MonitorOnce) { Start-Sleep -Seconds 5 }
} while (-not $MonitorOnce)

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

function Get-ClientSnapshot {
    if ($null -ne $env:CODEX_RECOVERY_FIXED_CLIENT_SNAPSHOT) {
        return @($env:CODEX_RECOVERY_FIXED_CLIENT_SNAPSHOT -split ';' | Where-Object { $_ })
    }
    if ($null -ne $env:CODEX_RECOVERY_FIXED_CLIENT_PID) {
        return @("Client:$($env:CODEX_RECOVERY_FIXED_CLIENT_PID)")
    }
    return @(
        Get-CimInstance Win32_Process `
            -Filter "Name = 'ChatGPT.exe' OR Name = 'Codex.exe'" `
            -ErrorAction SilentlyContinue |
            Where-Object { -not $_.CommandLine -or $_.CommandLine -notmatch '(^|\s)--type=' } |
            ForEach-Object {
                "$([System.IO.Path]::GetFileNameWithoutExtension($_.Name)):$($_.ProcessId)"
            } |
            Sort-Object -Unique
    )
}

function Get-RecordedClientSnapshot {
    if (-not (Test-Path -LiteralPath $ClientPidFile)) { return @() }
    return @(
        Get-Content -LiteralPath $ClientPidFile |
            ForEach-Object { $_.Trim() } |
            Where-Object { $_ }
    )
}

function Set-RecordedClientSnapshot([string[]]$Snapshot) {
    $directory = Split-Path -Parent $ClientPidFile
    New-Item -ItemType Directory -Path $directory -Force | Out-Null
    $temporary = "$ClientPidFile.tmp.$PID"
    [System.IO.File]::WriteAllLines($temporary, $Snapshot)
    Move-Item -LiteralPath $temporary -Destination $ClientPidFile -Force
}

function Invoke-ClientStartRecovery {
    $current = @(Get-ClientSnapshot)
    $recorded = @(Get-RecordedClientSnapshot)
    if ($current.Count -eq 0) {
        if ($recorded.Count -gt 0) { Set-RecordedClientSnapshot @() }
        return
    }
    $newProcesses = @($current | Where-Object { $_ -notin $recorded })
    if ($newProcesses.Count -eq 0) {
        if (($current -join "`n") -ne ($recorded -join "`n")) {
            Set-RecordedClientSnapshot $current
        }
        return
    }
    if ($StartDelay -gt 0) { Start-Sleep -Milliseconds ([int]($StartDelay * 1000)) }
    $confirmed = @(Get-ClientSnapshot)
    $stableNewProcesses = @($confirmed | Where-Object { $_ -notin $recorded })
    if ($stableNewProcesses.Count -eq 0) { return }
    & $RecoveryCommand --codex-home $CodexHome rebuild --reason client-start
    if ($LASTEXITCODE -ne 0) {
        throw "Recovery command failed with exit code $LASTEXITCODE."
    }
    Set-RecordedClientSnapshot $confirmed
}

do {
    try { Invoke-ClientStartRecovery } catch { Write-Warning $_ }
    if (-not $MonitorOnce) { Start-Sleep -Seconds 5 }
} while (-not $MonitorOnce)

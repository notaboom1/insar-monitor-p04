# WSL1 prerequisite only; no VirtualMachinePlatform, distribution download or reboot.
$ErrorActionPreference = 'Stop'
$reportPath = Join-Path (Split-Path $PSScriptRoot -Parent) 'work\wsl1-feature-enable-20261011.json'
if (Test-Path -LiteralPath $reportPath) { throw 'Existing report preserved; choose a fresh evidence path.' }
$report = [ordered]@{ started_at = [DateTime]::UtcNow.ToString('o'); feature = 'Microsoft-Windows-Subsystem-Linux'; status = 'STARTED'; restart_performed = $false; distribution_installed = $false }
try {
    $principal = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Administrator rights required.' }
    $state = Get-WindowsOptionalFeature -Online -FeatureName $report.feature
    $report.initial_state = [string]$state.State
    if ($state.State -eq 'Enabled') {
        $report.status = 'ALREADY_ENABLED'
        $report.restart_needed = $false
    } elseif ($state.State -eq 'EnablePending') {
        $report.status = 'RESTART_REQUIRED'
        $report.restart_needed = $true
    } else {
        $result = Enable-WindowsOptionalFeature -Online -FeatureName $report.feature -All -NoRestart
        $report.restart_needed = [bool]$result.RestartNeeded
        $report.status = if ($result.RestartNeeded) { 'RESTART_REQUIRED' } else { 'FEATURE_ENABLED' }
    }
} catch {
    $report.status = 'FAILED'
    $report.error = $_.Exception.Message
} finally {
    $report.completed_at = [DateTime]::UtcNow.ToString('o')
    $report | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $reportPath -Encoding UTF8
}
if ($report.status -eq 'FAILED') { exit 1 }

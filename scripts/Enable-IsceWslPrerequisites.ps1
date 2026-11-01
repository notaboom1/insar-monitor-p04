# Run from an Administrator PowerShell after enabling CPU virtualization in BIOS/UEFI.
# Enables Windows prerequisites only. Does not download a Linux distribution or restart.
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Open PowerShell as Administrator and run this script again.'
}
$computer = Get-CimInstance Win32_ComputerSystem
$processors = @(Get-CimInstance Win32_Processor)
if (-not $computer.HypervisorPresent -and
    @($processors | Where-Object { $_.VirtualizationFirmwareEnabled }).Count -eq 0) {
    throw 'CPU virtualization is disabled in BIOS/UEFI. Enable Intel VT-x or AMD SVM first. No changes made.'
}
$results = foreach ($feature in @('Microsoft-Windows-Subsystem-Linux', 'VirtualMachinePlatform')) {
    $current = Get-WindowsOptionalFeature -Online -FeatureName $feature
    if ($current.State -eq 'Enabled') {
        [pscustomobject]@{ Feature = $feature; State = 'AlreadyEnabled'; RestartNeeded = $false }
    } else {
        $enabled = Enable-WindowsOptionalFeature -Online -FeatureName $feature -All -NoRestart
        [pscustomobject]@{ Feature = $feature; State = 'EnableRequested'; RestartNeeded = $enabled.RestartNeeded }
    }
}
$results | Format-Table -AutoSize
Write-Output 'No automatic restart performed. Save your work and restart manually if RestartNeeded is True.'
Write-Output 'Linux distribution and ISCE2 installation are separate subsequent steps.'

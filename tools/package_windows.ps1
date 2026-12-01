param(
    [string]$Python = "py -3.12",
    [string]$Output = "build\windows-installer",
    [string]$InnoCompiler = "ISCC.exe",
    [switch]$SkipWorkerBuild,
    [switch]$SkipNativeWorker
)
$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
function Invoke-Checked {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Build command failed with exit code $LASTEXITCODE`: $Program" }
}
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) { throw "Build the Windows installer on Windows x64." }
$ResolvedCompiler = Get-Command $InnoCompiler -ErrorAction Stop | Select-Object -ExpandProperty Source
$PythonParts = $Python -split "\s+"
$PythonCommand = Get-Command $PythonParts[0] -ErrorAction Stop | Select-Object -ExpandProperty Source
$PythonArgs = @($PythonParts | Select-Object -Skip 1)
$Version = (& $PythonCommand @PythonArgs -c "import platform,sys; assert platform.machine().lower() in ('amd64','x86_64'); assert sys.version_info[:2] in ((3,12),(3,13)); print(f'{sys.version_info.major}.{sys.version_info.minor}')").Trim()
if ($LASTEXITCODE -ne 0) { throw "Use 64-bit CPython 3.12 or 3.13." }
$PythonExe = (& $PythonCommand @PythonArgs -c "import sys; print(sys.executable)").Trim()
if (-not [System.IO.Path]::IsPathRooted($Output)) { $Output = Join-Path $Root $Output }
$Output = [System.IO.Path]::GetFullPath($Output)
if (Test-Path $Output) { throw "Use a new output directory; existing builds are preserved: $Output" }
New-Item -ItemType Directory -Path $Output | Out-Null
$Vendor = Join-Path $Root "third_party\psinsar-engine-0.2.0"
if (-not $SkipWorkerBuild) {
    $WorkerArgs = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", (Join-Path $Vendor "packaging\build_windows.ps1"), "-Python", $PythonExe)
    if ($SkipNativeWorker) { $WorkerArgs += "-SkipNative" }
    Invoke-Checked "powershell.exe" $WorkerArgs
}
$WorkerDir = Join-Path $Vendor "dist\psinsar-worker"
if (-not (Test-Path (Join-Path $WorkerDir "psinsar-worker.exe"))) { throw "Frozen PS-InSAR worker missing: run packaging/build_windows.ps1." }
$Venv = Join-Path $Output "host-build-env"
Invoke-Checked $PythonExe @("-m", "venv", $Venv)
$BuildPython = Join-Path $Venv "Scripts\python.exe"
Push-Location $Root
try {
    Invoke-Checked $BuildPython @("-m", "pip", "install", ".[ps-engine]", $Vendor, "pyinstaller==6.22.3")
    Invoke-Checked $BuildPython @("-m", "PyInstaller", "packaging\host.spec", "--clean", "--noconfirm", "--distpath", (Join-Path $Output "frozen"), "--workpath", (Join-Path $Output "pyinstaller-work"))
} finally { Pop-Location }
$HostDir = Join-Path $Output "frozen\InSAR-Monitor"
$InstallerOutput = Join-Path $Output "installer"
New-Item -ItemType Directory -Path $InstallerOutput | Out-Null
Invoke-Checked $ResolvedCompiler @("/DHOST_BUNDLE_DIR=$HostDir", "/DPSINSAR_WORKER_DIR=$WorkerDir", "/O$InstallerOutput", (Join-Path $Root "packaging\insar_monitor.iss"))
Write-Output "Windows installer: $InstallerOutput"
Write-Output "The worker build's synthetic checks are not real SAR validation; clean-VM install and real-stack tests remain separate."

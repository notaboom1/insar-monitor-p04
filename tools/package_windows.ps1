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
if (Test-Path -LiteralPath $Python -PathType Leaf) {
    # Accept a full executable path even when the user profile contains spaces.
    $PythonCommand = (Resolve-Path -LiteralPath $Python).Path
    $PythonArgs = @()
} else {
    $PythonParts = $Python -split "\s+"
    $PythonCommand = Get-Command $PythonParts[0] -ErrorAction Stop | Select-Object -ExpandProperty Source
    $PythonArgs = @($PythonParts | Select-Object -Skip 1)
}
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
Invoke-Checked $PythonExe @("-m", "venv", "--without-pip", $Venv)
$BuildPython = Join-Path $Venv "Scripts\python.exe"
# Python's ensurepip creates a random temporary directory that can inherit
# restrictive ACLs on managed Windows profiles. Seed pip from the selected
# build interpreter instead, keeping package installs inside the build venv.
$PipPackage = (& $PythonCommand @PythonArgs -c "import pathlib,pip; print(pathlib.Path(pip.__file__).parent)").Trim()
if ($LASTEXITCODE -ne 0 -or -not (Test-Path (Join-Path $PipPackage "__main__.py"))) { throw "The selected build Python must have pip installed." }
$BuildSitePackages = Join-Path $Venv "Lib\site-packages"
New-Item -ItemType Directory -Path $BuildSitePackages -Force | Out-Null
Copy-Item -LiteralPath $PipPackage -Destination $BuildSitePackages -Recurse
Push-Location $Root
try {
    Invoke-Checked $BuildPython @("-m", "pip", "install", "-r", (Join-Path $Root "requirements-runtime.lock"))
    Invoke-Checked $BuildPython @("-m", "pip", "install", "-r", (Join-Path $Root "requirements-io.lock"))
    Invoke-Checked $BuildPython @("-m", "pip", "install", "-r", (Join-Path $Vendor "requirements-runtime.txt"))
    Invoke-Checked $BuildPython @("-m", "pip", "install", "bpack==1.3.1", "bitstruct==8.24.0", "pyerfa==2.0.1.5")
    Invoke-Checked $BuildPython @("-m", "pip", "install", "pyinstaller==6.22.3")
    Invoke-Checked $BuildPython @("-m", "PyInstaller", "packaging\host.spec", "--clean", "--noconfirm", "--distpath", (Join-Path $Output "frozen"), "--workpath", (Join-Path $Output "pyinstaller-work"))
} finally { Pop-Location }
$HostDir = Join-Path $Output "frozen\InSAR-Monitor"
$InstallerOutput = Join-Path $Output "installer"
New-Item -ItemType Directory -Path $InstallerOutput | Out-Null
Invoke-Checked $ResolvedCompiler @("/DHOST_BUNDLE_DIR=$HostDir", "/DPSINSAR_WORKER_DIR=$WorkerDir", "/O$InstallerOutput", (Join-Path $Root "packaging\insar_monitor.iss"))
Write-Output "Windows installer: $InstallerOutput"
Write-Output "The worker build's synthetic checks are not real SAR validation; clean-VM install and real-stack tests remain separate."

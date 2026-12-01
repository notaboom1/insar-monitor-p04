param(
    [string]$Python = "python",
    [string]$Output = "build\windows-release",
    [string]$OfflineWheelhouse = "",
    [switch]$FreezeSmokeHost
)
$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

function Invoke-Checked {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Build command failed with exit code $LASTEXITCODE" }
}

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if ([System.Environment]::OSVersion.Platform -ne "Win32NT") {
    throw "Build the Windows release on Windows. Cross-building is not a Windows test."
}
$Python = (Get-Command $Python -ErrorAction Stop).Source
$Version = (& $Python -c "import platform,sys; assert platform.machine().lower() in ('amd64','x86_64'); assert sys.version_info[:2] in ((3,12),(3,13)); print(f'{sys.version_info.major}.{sys.version_info.minor}')").Trim()
if ($LASTEXITCODE -ne 0) { throw "Use 64-bit CPython 3.12 or 3.13" }
if (-not [System.IO.Path]::IsPathRooted($Output)) { $Output = Join-Path $Root $Output }
$Output = [System.IO.Path]::GetFullPath($Output)
if (Test-Path $Output) { throw "Use a new output directory; existing builds are preserved: $Output" }
New-Item -ItemType Directory -Path $Output | Out-Null
$BuildTree = Join-Path $Output "source"
Invoke-Checked $Python @((Join-Path $Root "tools\bundle_host.py"), "copy-sources", $Root, $BuildTree)
$Venv = Join-Path $Output "build-env"
Invoke-Checked $Python @("-m", "venv", $Venv)
$BuildPython = Join-Path $Venv "Scripts\python.exe"
$RuntimeLock = Join-Path $BuildTree "requirements-windows.lock"
$Tools = @("build==1.6.1", "setuptools==84.2.1", "wheel==0.48.0", "pytest==9.2.0", "cmake==4.4.5", "pyinstaller==6.22.3", "pyinstaller-hooks-contrib==2026.10")
$FindLinks = @()
if ($OfflineWheelhouse) {
    $OfflineWheelhouse = (Resolve-Path $OfflineWheelhouse).Path
    $FindLinks = @("--no-index", "--find-links", $OfflineWheelhouse)
}
Invoke-Checked $BuildPython (@("-m", "pip", "install", "--only-binary=:all:", "-r", $RuntimeLock) + $FindLinks + $Tools)

$SavedPythonPath = $env:PYTHONPATH
Push-Location $BuildTree
try {
    # The static MSVC runtime is selected by CMake. No Fortran compiler is used.
    Invoke-Checked $BuildPython @("tools\build_native.py", "--arch", "x64", "--cmake", (Join-Path $Venv "Scripts\cmake.exe"))
    $env:PYTHONPATH = Join-Path $BuildTree "src"
    Invoke-Checked $BuildPython @("-c", "from isce2_s1._native import backend_info; b=backend_info(); print(b); assert b['available'] and b['backend']=='native'")
    Invoke-Checked $BuildPython @("-m", "pytest", "-q", "--junitxml", (Join-Path $Output "windows-tests.xml"))
    Invoke-Checked $BuildPython @("-m", "isce2_s1", "windows-evidence", (Join-Path $Output "windows-execution"), "--junit", (Join-Path $Output "windows-tests.xml"))
    $WheelDir = Join-Path $Output "wheelhouse"
    New-Item -ItemType Directory -Path $WheelDir | Out-Null
    Invoke-Checked $BuildPython @("-m", "build", "--wheel", "--no-isolation", "--outdir", $WheelDir, "--config-setting=--build-option=--plat-name=win_amd64")
    $Wheels = @(Get-ChildItem -Path $WheelDir -Filter "isce2_s1-*-win_amd64.whl")
    if ($Wheels.Count -ne 1) { throw "Expected one Windows module wheel" }
    $Wheel = $Wheels[0].FullName
    Invoke-Checked $BuildPython @("tools\bundle_host.py", "check-wheel", $Wheel)
    Invoke-Checked $BuildPython (@("-m", "pip", "download", "--only-binary=:all:", "-r", $RuntimeLock, "--dest", $WheelDir) + $FindLinks)
    & $BuildPython -m pip freeze | Out-File -FilePath (Join-Path $Output "build-environment.txt") -Encoding utf8
    if ($LASTEXITCODE -ne 0) { throw "Cannot record build environment" }

    # Verify installed bytes in a clean interpreter and a Unicode path. The
    # source PYTHONPATH is removed so this cannot accidentally import the tree.
    $Clean = Join-Path $Output "Чисте середовище with spaces"
    Invoke-Checked $Python @("-m", "venv", $Clean)
    $CleanPython = Join-Path $Clean "Scripts\python.exe"
    Remove-Item Env:PYTHONPATH
    Invoke-Checked $CleanPython @("-m", "pip", "install", "--no-index", "--find-links", $WheelDir, $Wheel, "-r", $RuntimeLock)
    Push-Location $Output
    try {
        Invoke-Checked $CleanPython @("-c", "import numpy,scipy,tifffile,h5py,erfa; from isce2_s1._native import backend_info; b=backend_info(); print(b); assert b['available'] and b['backend']=='native'")
        Invoke-Checked $CleanPython @("-m", "isce2_s1", "self-test", "--require-native", "--output", (Join-Path $Output "installed-self-test.json"))
        Invoke-Checked $CleanPython @("-m", "isce2_s1", "windows-evidence", (Join-Path $Output "installed-windows-execution"), "--junit", (Join-Path $Output "windows-tests.xml"))
    } finally { Pop-Location }
    Invoke-Checked $BuildPython @("tools\bundle_host.py", "stage", "--wheelhouse", $WheelDir, "--wheel", $Wheel, "--destination", (Join-Path $Output "host-payload"), "--requirements", $RuntimeLock, "--python-version", $Version)

    if ($FreezeSmokeHost) {
        Invoke-Checked $BuildPython @("-m", "pip", "install", "--no-deps", $Wheel)
        $env:ISCE2_HOST_ENTRY = Join-Path $BuildTree "packaging\smoke_host.py"
        $env:ISCE2_HOST_NAME = "InSAR-Embedded-Smoke"
        Invoke-Checked $BuildPython @("-m", "PyInstaller", "--noconfirm", "--distpath", (Join-Path $Output "frozen"), "packaging\host.spec")
        $Exe = Join-Path $Output "frozen\InSAR-Embedded-Smoke\InSAR-Embedded-Smoke.exe"
        Invoke-Checked $Exe @()
    }
} finally {
    if ($null -eq $SavedPythonPath) { Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue }
    else { $env:PYTHONPATH = $SavedPythonPath }
    Remove-Item Env:ISCE2_HOST_ENTRY -ErrorAction SilentlyContinue
    Remove-Item Env:ISCE2_HOST_NAME -ErrorAction SilentlyContinue
    Pop-Location
}
Write-Output "Windows build outputs: $Output"
Write-Output "This is a module payload and build evidence. The host application's installer is assembled separately."

param(
    [string]$Python = "python",
    [switch]$SkipNative,
    [string]$CMakeGenerator = "Visual Studio 17 2022"
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw "Build this Windows bundle on Windows x64. This is not a cross compiler."
}
function Invoke-Checked {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Command failed with exit code $LASTEXITCODE`: $Program" }
}
$SavedEnvironment = @{}
$SavedOutputEncoding = $OutputEncoding
$SavedConsoleInputEncoding = [Console]::InputEncoding
$SavedConsoleOutputEncoding = [Console]::OutputEncoding
foreach ($Name in @("PATH", "PYTHONPATH", "PYTHONHOME", "PYTHONIOENCODING", "PSINSAR_NATIVE", "PSINSAR_NATIVE_LIBRARY",
                   "PSINSAR_NUM_THREADS", "OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")) {
    $SavedEnvironment[$Name] = [Environment]::GetEnvironmentVariable($Name, "Process")
}
try {
    # Windows PowerShell 5.1 otherwise pipes native stdin as ASCII. Match the
    # worker's UTF-8 NDJSON contract in both directions, including Unicode paths.
    $Utf8Encoding = [System.Text.UTF8Encoding]::new($false)
    $OutputEncoding = $Utf8Encoding
    [Console]::InputEncoding = $Utf8Encoding
    [Console]::OutputEncoding = $Utf8Encoding
    # Neither source imports nor an externally configured kernel may satisfy
    # the installed/frozen checks accidentally.
    $env:PYTHONPATH = $null
    $env:PYTHONHOME = $null
    $env:PSINSAR_NATIVE_LIBRARY = $null
    $env:PYTHONIOENCODING = "utf-8"
    $env:PSINSAR_NUM_THREADS = "1"
    $env:OPENBLAS_NUM_THREADS = "1"
    $env:OMP_NUM_THREADS = "1"
    $env:MKL_NUM_THREADS = "1"
    Invoke-Checked -Program $Python -Arguments @("-c", "import sys, sysconfig; assert sysconfig.get_platform() == 'win-amd64', 'Use Windows x64 Python'; assert (3,11) <= sys.version_info[:2] < (3,14), 'Use Python 3.11-3.13'")
    Invoke-Checked -Program $Python -Arguments @("-m", "venv", "--clear", ".build-venv")
    $BuildPython = Join-Path $Root ".build-venv\Scripts\python.exe"
    Invoke-Checked -Program $BuildPython -Arguments @("-m", "pip", "install", "-r", "requirements-build.txt")
    if (-not $SkipNative) {
        $NativeBuild = Join-Path $Root "build\windows-native"
        $Configure = @("-S", "native", "-B", $NativeBuild, "-G", $CMakeGenerator)
        if ($CMakeGenerator -like "Visual Studio*") { $Configure += @("-A", "x64") }
        Invoke-Checked -Program "cmake" -Arguments $Configure
        Invoke-Checked -Program "cmake" -Arguments @("--build", $NativeBuild, "--config", "Release")
        $Dll = Join-Path $NativeBuild "Release\pskernels.dll"
        if (-not (Test-Path $Dll)) { $Dll = Join-Path $NativeBuild "pskernels.dll" }
        if (-not (Test-Path $Dll)) { throw "C++ Release build did not produce pskernels.dll" }
        New-Item "src\psinsar\_native" -ItemType Directory -Force | Out-Null
        Copy-Item $Dll "src\psinsar\_native\pskernels.dll" -Force
        $env:PSINSAR_NATIVE = "require"
    } else {
        # worker.spec excludes stale native files when this mode is off.
        $env:PSINSAR_NATIVE = "off"
    }
    Invoke-Checked -Program $BuildPython -Arguments @("packaging\prepare_bundle.py")
    Invoke-Checked -Program $BuildPython -Arguments @("-m", "pip", "install", "--no-deps", "--no-build-isolation", ".")
    $TestArguments = @("-m", "pytest", "-q", "--junitxml=build\windows-tests.xml")
    if ($SkipNative) { $TestArguments += @("--ignore=tests/test_native.py") }
    Invoke-Checked -Program $BuildPython -Arguments $TestArguments
    Invoke-Checked -Program $BuildPython -Arguments @("-m", "PyInstaller", "packaging\worker.spec", "--clean", "--noconfirm")
    $Worker = Join-Path $Root "dist\psinsar-worker\psinsar-worker.exe"
    $Smoke = Join-Path ([System.IO.Path]::GetTempPath()) ("PS engine " + [char]0x0414 + [char]0x0430 + [char]0x043D + [char]0x0456 + " " + [guid]::NewGuid().ToString())
    # The entire demonstration runs without developer programs on PATH, and
    # from outside the source checkout. This is still not a clean Windows VM.
    $env:PATH = Join-Path $env:SystemRoot "System32"
    Push-Location ([System.IO.Path]::GetTempPath())
    try {
        Invoke-Checked -Program $Worker -Arguments @("capabilities")
        Invoke-Checked -Program $Worker -Arguments @("check-runtime")
        Invoke-Checked -Program $Worker -Arguments @("demo", "--output", $Smoke)
        $Validation = Get-Content (Join-Path $Smoke "synthetic_validation.json") -Raw | ConvertFrom-Json
        if ($Validation.status -ne "PASSED_SYNTHETIC_ONLY") { throw "Frozen worker numerical smoke test failed" }
        Invoke-Checked -Program $Worker -Arguments @("inspect", (Join-Path $Smoke "demo_stack.h5"))
        Invoke-Checked -Program $Worker -Arguments @("run", (Join-Path $Smoke "demo_stack.h5"), "--config", (Join-Path $Smoke "demo_config.json"), "--output", (Join-Path $Smoke "isolated-run"))
        Invoke-Checked -Program $Worker -Arguments @("run", (Join-Path $Smoke "demo_stack.h5"), "--config", (Join-Path $Root "examples\demo_clap_space_time_config.json"), "--output", (Join-Path $Smoke "spectral-temporal-run"))
        [System.IO.File]::WriteAllText((Join-Path $Smoke "tiles.json"), '{"tile_size_m":240,"halo_m":120,"min_shared_points":3}', [System.Text.UTF8Encoding]::new($false))
        Invoke-Checked -Program $Worker -Arguments @("run-tiled", (Join-Path $Smoke "demo_stack.h5"), "--config", (Join-Path $Smoke "demo_config.json"), "--tile-config", (Join-Path $Smoke "tiles.json"), "--output", (Join-Path $Smoke "tiled-run"))
        Invoke-Checked -Program $Worker -Arguments @("run-tiled", (Join-Path $Smoke "demo_stack.h5"), "--config", (Join-Path $Smoke "demo_config.json"), "--tile-config", (Join-Path $Smoke "tiles.json"), "--output", (Join-Path $Smoke "tiled-run"), "--resume")
        $ProtocolRequest = @{id="frozen-inspect";method="inspect";params=@{stack_path=(Join-Path $Smoke "demo_stack.h5")}} | ConvertTo-Json -Compress
        $ProtocolOutput = $ProtocolRequest | & $Worker worker
        if ($LASTEXITCODE -ne 0) { throw "Frozen NDJSON worker failed" }
        $ProtocolReply = $ProtocolOutput | ConvertFrom-Json
        if ($ProtocolReply.id -ne "frozen-inspect" -or $ProtocolReply.event -ne "completed") { throw "Frozen NDJSON protocol did not return its correlated terminal event" }
    } finally { Pop-Location }
    Copy-Item (Join-Path $Smoke "synthetic_validation.json") "build\windows-frozen-validation.json" -Force
    Copy-Item (Join-Path $Smoke "tiled-run\quality.json") "build\windows-frozen-tiling.json" -Force
    Compress-Archive -Path "dist\psinsar-worker" -DestinationPath "dist\psinsar-worker-windows-x64.zip" -Force
    Write-Host "Worker bundle built. Include its entire directory in the parent application's installer."
    Write-Host "This build checks synthetic numerics with a restricted PATH; clean-VM and real-stack acceptance are separate."
} finally {
    $OutputEncoding = $SavedOutputEncoding
    [Console]::InputEncoding = $SavedConsoleInputEncoding
    [Console]::OutputEncoding = $SavedConsoleOutputEncoding
    foreach ($Name in $SavedEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($Name, $SavedEnvironment[$Name], "Process")
    }
}

param(
    [string]$PythonPath,
    [ValidateRange(1024, 65535)][int]$Port = 8000
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
if (-not $PythonPath) {
    foreach ($candidate in @('.venv312\Scripts\python.exe', '.venv\Scripts\python.exe')) {
        $resolvedCandidate = Join-Path $projectRoot $candidate
        if (Test-Path -LiteralPath $resolvedCandidate -PathType Leaf) {
            $PythonPath = $resolvedCandidate
            break
        }
    }
}
if (-not $PythonPath -or -not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
    throw 'Python environment not found. Supply -PythonPath with the project Python executable.'
}
$PythonPath = (Resolve-Path -LiteralPath $PythonPath).Path
$sourceDirectory = Join-Path $projectRoot 'src'
if (-not (Test-Path -LiteralPath (Join-Path $sourceDirectory 'insar_monitor\api.py') -PathType Leaf)) {
    throw 'Application files are missing. Run the launcher from the complete project folder.'
}
$portProbe = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $Port)
try {
    $portProbe.Start()
}
catch [System.Net.Sockets.SocketException] {
    throw "Local port $Port is unavailable. Close the other application or use -Port with another port."
}
finally {
    $portProbe.Stop()
}
Push-Location -LiteralPath $projectRoot
try {
    & $PythonPath -c 'import uvicorn, fastapi, numpy, pyproj, shapely'
    if ($LASTEXITCODE -ne 0) {
        throw 'Required application dependencies are missing. Follow the installation instructions first.'
    }
    Write-Host "InSAR Monitor: http://127.0.0.1:$Port/ui/"
    Write-Host 'Keep this terminal open. Press Ctrl+C to stop the local application.'
    & $PythonPath -m uvicorn insar_monitor.api:app --app-dir $sourceDirectory --host 127.0.0.1 --port $Port
    if ($LASTEXITCODE -ne 0) {
        throw "Local application stopped with exit code $LASTEXITCODE."
    }
}
finally {
    Pop-Location
}

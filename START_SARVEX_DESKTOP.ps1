$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonCandidates = @(
    (Join-Path $repoRoot '.venv312\Scripts\python.exe'),
    (Join-Path $repoRoot '.venv\Scripts\python.exe')
)
$pythonExe = $pythonCandidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
if (-not $pythonExe) {
    throw 'SARVEX Desktop needs the repository virtual environment. Create .venv312 or .venv and install the desktop dependencies first.'
}
Start-Process -FilePath $pythonExe -ArgumentList @('-m', 'insar_monitor.desktop') `
    -WorkingDirectory $repoRoot -WindowStyle Hidden
Write-Output 'SARVEX Desktop is starting. The browser will open when the local server is ready.'

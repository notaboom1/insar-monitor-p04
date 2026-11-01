param(
    [string]$PythonPath = 'C:\Nick\envs\burst2safe\python.exe',
    [string]$Output = '.\work\parent-slcs-range-probe-20261010.json'
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$probeScript = Join-Path $PSScriptRoot 'probe_parent_slc_archives.py'
$inputs = Join-Path $projectRoot 'work\parent-slcs-range-probe-inputs-20261010.json'
if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
    throw "Burst2safe Python was not found: $PythonPath"
}
if (-not (Test-Path -LiteralPath $inputs -PathType Leaf)) {
    throw "Probe input manifest is missing: $inputs"
}
if (-not $env:EARTHDATA_TOKEN) {
    throw 'EARTHDATA_TOKEN is not set. Run this in the PowerShell window where your token is already configured; do not put the token in the command.'
}
$outputPath = [System.IO.Path]::GetFullPath($Output)
if (Test-Path -LiteralPath $outputPath) {
    throw "Refusing to overwrite an existing report: $outputPath"
}
& $PythonPath $probeScript --inputs $inputs --output $outputPath
if ($LASTEXITCODE -ne 0) {
    throw "Range-only parent-SLC probe failed with exit code $LASTEXITCODE."
}

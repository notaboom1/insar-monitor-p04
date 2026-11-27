param(
    [Parameter(Mandatory = $true)][string]$ReferenceSafe,
    [Parameter(Mandatory = $true)][string]$SecondarySafe,
    [Parameter(Mandatory = $true)][string]$Plan,
    [Parameter(Mandatory = $true)][string]$Output,
    [string]$PythonPath,
    [ValidateRange(0, 10000)][int]$Stack = 0,
    [ValidateRange(0, 10000)][int]$ReferenceEpoch = 0,
    [ValidateRange(0, 10000)][int]$SecondaryEpoch = 1
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$sourceDirectory = Join-Path $projectRoot 'src'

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
    throw 'Project Python was not found. Supply -PythonPath with the environment Python executable.'
}
foreach ($inputPath in @($ReferenceSafe, $SecondarySafe, $Plan)) {
    if (-not (Test-Path -LiteralPath $inputPath -PathType Leaf)) {
        throw "Required input does not exist: $inputPath"
    }
}
$ReferenceSafe = (Resolve-Path -LiteralPath $ReferenceSafe).Path
$SecondarySafe = (Resolve-Path -LiteralPath $SecondarySafe).Path
$Plan = (Resolve-Path -LiteralPath $Plan).Path
$outputPath = [System.IO.Path]::GetFullPath($Output)
if (Test-Path -LiteralPath $outputPath) {
    throw "Refusing to overwrite an existing report: $outputPath"
}
$outputParent = Split-Path -Parent $outputPath
if (-not (Test-Path -LiteralPath $outputParent -PathType Container)) {
    throw "Report folder does not exist: $outputParent"
}

$pythonPath = (Resolve-Path -LiteralPath $PythonPath).Path
$oldPythonPath = $env:PYTHONPATH
Push-Location -LiteralPath $projectRoot
try {
    # The p04 virtual environment may be shared with the sibling checkout.
    # Prioritize this checkout's source tree for this process only.
    $env:PYTHONPATH = $sourceDirectory
    & $pythonPath -m insar_monitor.cli validate-multiburst-pair `
        $ReferenceSafe $SecondarySafe $Plan `
        --stack $Stack `
        --reference-epoch $ReferenceEpoch `
        --secondary-epoch $SecondaryEpoch `
        --output $outputPath
    if ($LASTEXITCODE -ne 0) {
        throw "SAFE pair validation failed with exit code $LASTEXITCODE."
    }
    if (-not (Test-Path -LiteralPath $outputPath -PathType Leaf)) {
        throw 'Validation finished without writing the requested report.'
    }
    $report = Get-Content -LiteralPath $outputPath -Raw | ConvertFrom-Json
    Write-Host "Pair status: $($report.status)"
    Write-Host "Scientific readiness: $($report.scientific_readiness)"
    Write-Host "Report: $outputPath"
}
finally {
    $env:PYTHONPATH = $oldPythonPath
    Pop-Location
}

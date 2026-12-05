# Run only in a clean throwaway Windows user profile. A successful run leaves
# its preservation marker under LocalAppData\InSARMonitorDesktop as evidence.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$InstallerPath,
    [Parameter(Mandatory=$true)][string]$BuildReportPath,
    [Parameter(Mandatory=$true)][string]$AcceptanceDriverPath,
    [Parameter(Mandatory=$true)][string]$EvidenceDirectory,
    [string]$BrowserPythonPath,
    [string]$BrowserSmokeScriptPath
)

$ErrorActionPreference = 'Stop'
$installDirectory = Join-Path $env:LOCALAPPDATA 'Programs\InSARMonitorDesktop'
$userDataDirectory = Join-Path $env:LOCALAPPDATA 'InSARMonitorDesktop'
$uninstallKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\InSARMonitorDesktop'
$installer = (Resolve-Path -LiteralPath $InstallerPath).Path
$buildPath = (Resolve-Path -LiteralPath $BuildReportPath).Path
$driver = (Resolve-Path -LiteralPath $AcceptanceDriverPath).Path
$browserPython = $null
$browserScript = $null
if ($BrowserPythonPath -or $BrowserSmokeScriptPath) {
    if (-not $BrowserPythonPath -or -not $BrowserSmokeScriptPath) {
        throw 'BrowserPythonPath and BrowserSmokeScriptPath must be provided together.'
    }
    $browserPython = (Resolve-Path -LiteralPath $BrowserPythonPath).Path
    $browserScript = (Resolve-Path -LiteralPath $BrowserSmokeScriptPath).Path
}
$evidence = [IO.Path]::GetFullPath($EvidenceDirectory)
$connectionFile = Join-Path $evidence 'browser-connection.json'
$reportPath = Join-Path $evidence 'installer-acceptance.json'
$report = [ordered]@{
    schema = 'native-desktop-installer-acceptance/2'
    status = 'RUNNING'
    installer_sha256 = $null
    source_revision = $null
    product_version = $null
    installed_payload_manifest_sha256 = $null
    runtime_acceptance = $null
    browser_two_job_check = $null
    uninstall_exit_code = $null
    uninstall_cleanup = $null
    user_data_preserved_after_uninstall = $false
    user_data_marker_sha256 = $null
    scientific_readiness = 'NOT_VALIDATED'
    scientific_acceptance = $false
}

function Get-Sha256([string]$Path) {
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Start-HiddenAndWait([string]$FilePath, [string[]]$Arguments, [string]$WorkingDirectory, [int]$TimeoutSeconds=900) {
    $process = Start-Process -FilePath $FilePath -ArgumentList $Arguments -WorkingDirectory $WorkingDirectory -WindowStyle Hidden -PassThru
    if (-not $process.WaitForExit($TimeoutSeconds * 1000)) {
        throw "Process exceeded ${TimeoutSeconds}s: $FilePath"
    }
    $process.Refresh()
    if ($process.ExitCode -ne 0) {
        throw "Process returned $($process.ExitCode): $FilePath"
    }
    return $process
}

function Assert-SourceAndBuildIdentity($BuildReport, [string]$Repository) {
    if ($BuildReport.schema_version -ne 'insar-monitor-windows-build/1' -or
        $BuildReport.status -ne 'BUILT_NOT_WINDOWS_EXECUTED' -or
        -not $BuildReport.source_revision -or -not $BuildReport.installer -or
        -not $BuildReport.payload_manifest.sha256) {
        throw 'The build report is incomplete or was not produced by the current Windows release builder.'
    }
    $revision = (& git -C $Repository rev-parse HEAD).Trim()
    if ($LASTEXITCODE -ne 0 -or $revision -ne $BuildReport.source_revision) {
        throw 'The source checkout SHA differs from the SHA recorded for this installer.'
    }
    $dirty = & git -C $Repository status --porcelain --untracked-files=all
    if ($LASTEXITCODE -ne 0 -or $dirty) {
        throw 'Use a clean checkout of the exact source revision recorded in the build report.'
    }
}

function Install-And-Verify([string]$Label, $BuildReport) {
    Start-HiddenAndWait $installer @('/S') $env:TEMP 600 | Out-Null
    if (-not (Test-Path -LiteralPath $installDirectory -PathType Container)) {
        throw "$Label installer did not create the per-user installation directory."
    }
    $manifestPath = Join-Path $installDirectory 'payload-manifest.json'
    if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) {
        throw "$Label install is missing payload-manifest.json."
    }
    $manifestHash = Get-Sha256 $manifestPath
    if ($manifestHash -ne $BuildReport.payload_manifest.sha256) {
        throw "$Label installed manifest does not match the build report."
    }
    $manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($manifest.source_revision -ne $BuildReport.source_revision -or
        $manifest.product_version -ne $BuildReport.product_version) {
        throw "$Label installed payload identity differs from the build report."
    }
    $registration = Get-ItemProperty -LiteralPath $uninstallKey
    if ($registration.DisplayVersion -ne $BuildReport.product_version -or
        $registration.InstallLocation -ne $installDirectory) {
        throw "$Label Windows Apps registration has the wrong version or installation path."
    }
    $report.installed_payload_manifest_sha256 = $manifestHash

    $acceptanceDirectory = Join-Path $evidence ("runtime-" + $Label)
    New-Item -ItemType Directory -Path $acceptanceDirectory -ErrorAction Stop | Out-Null
    $acceptanceOutputDirectory = Join-Path $acceptanceDirectory 'bundle-acceptance'
    $stdout = Join-Path $acceptanceDirectory 'driver.stdout.log'
    $stderr = Join-Path $acceptanceDirectory 'driver.stderr.log'
    $python = Join-Path $installDirectory 'python\python.exe'
    $arguments = @('-I','-B','-u','-X','utf8',('"' + $driver + '"'),
        '--bundle-dir',('"' + $installDirectory + '"'),
        '--output-dir',('"' + $acceptanceOutputDirectory + '"'), '--timeout-seconds','600')
    $process = Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $acceptanceDirectory `
        -WindowStyle Hidden -PassThru -RedirectStandardOutput $stdout -RedirectStandardError $stderr
    if (-not $process.WaitForExit(1200 * 1000)) {
        throw "$Label private-runtime acceptance exceeded 1200 seconds; inspect $acceptanceDirectory."
    }
    $process.Refresh()
    if ($process.ExitCode -ne 0) {
        throw "$Label private-runtime acceptance failed; inspect $stdout, $stderr and acceptance.json."
    }
    $acceptancePath = Join-Path $acceptanceOutputDirectory 'acceptance.json'
    $acceptance = Get-Content -LiteralPath $acceptancePath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($acceptance.status -ne 'WINDOWS_BUNDLE_RUNTIME_ACCEPTANCE_PASSED' -or
        -not $acceptance.native_launcher_automated_execution -or
        -not $acceptance.http_worker_job -or
        $acceptance.external_sbas_comparison.decision -ne 'NUMERICAL_PASS' -or
        -not $acceptance.observation_exports.json_sha256 -or
        -not $acceptance.validation_protocol.protocol_sha256) {
        throw "$Label did not complete the private runtime, actual launcher and HTTP worker acceptance."
    }
    return $acceptance
}

function Invoke-InstalledBrowserAcceptance([string]$ComparisonInputPath) {
    $session = [Microsoft.PowerShell.Commands.WebRequestSession]::new()
    $serverProcess = $null
    $browserProcess = $null
    $origin = $null
    $browserSessionFile = $null
    try {
        $arguments = @('--connection-file', ('"' + $connectionFile + '"'))
        if ($null -ne $browserPython) { $arguments = @('--no-browser') + $arguments }
        $serverProcess = Start-Process -FilePath (Join-Path $installDirectory 'InSARMonitor.exe') `
            -ArgumentList $arguments -WorkingDirectory $installDirectory -WindowStyle Hidden -PassThru
        $deadline = [DateTime]::UtcNow.AddSeconds(60)
        while (-not (Test-Path -LiteralPath $connectionFile -PathType Leaf) -and [DateTime]::UtcNow -lt $deadline) {
            if ($serverProcess.HasExited) { throw 'Installed launcher exited before the local connection was ready.' }
            Start-Sleep -Milliseconds 200
        }
        if (-not (Test-Path -LiteralPath $connectionFile -PathType Leaf)) {
            throw 'Installed desktop did not report its loopback connection within 60 seconds.'
        }
        $connection = Get-Content -LiteralPath $connectionFile -Raw -Encoding UTF8 | ConvertFrom-Json
        # PowerShell consumes the one-time bootstrap token; the browser receives
        # only its short-lived session cookie through a separate temp file.
        $origin = [string]$connection.origin
        if ($origin -notmatch '^http://127\.0\.0\.1:\d+$' -or
            -not $connection.bootstrap_url.StartsWith($origin + '/bootstrap?token=')) {
            throw 'Installed application returned an unexpected non-loopback connection.'
        }
        Invoke-WebRequest -Uri $connection.bootstrap_url -WebSession $session -TimeoutSec 15 | Out-Null
        $headers = @{ Origin = $origin; 'X-Insar-Request' = '1' }
        $capabilities = Invoke-RestMethod -Uri ($origin + '/api/capabilities') -WebSession $session -Headers $headers -TimeoutSec 15
        if ($capabilities.queue_status.state -ne 'RUNNING' -or
            -not ($capabilities.examples | Where-Object { $_.id -eq 'fernandina' })) {
            throw 'Installed local UI is not serving the pinned Fernandina example and worker queue.'
        }

        $browserReport = $null
        if ($null -ne $browserPython) {
            $browserOutput = Join-Path $evidence 'browser-acceptance'
            $browserStdout = Join-Path $evidence 'browser-driver.stdout.log'
            $browserStderr = Join-Path $evidence 'browser-driver.stderr.log'
            $sessionCookie = @($session.Cookies.GetCookies([Uri]$origin) | Where-Object { $_.Name -eq 'insar_session' } | Select-Object -First 1)
            if ($sessionCookie.Count -ne 1 -or [string]::IsNullOrEmpty($sessionCookie[0].Value)) {
                throw 'The installed local session cookie was not retained for the browser driver.'
            }
            $browserSessionFile = Join-Path $env:TEMP ('insar-browser-session-' + [Guid]::NewGuid().ToString('N') + '.json')
            $browserSession = [ordered]@{ origin = $origin; session_cookie = [string]$sessionCookie[0].Value }
            [IO.File]::WriteAllText($browserSessionFile, ($browserSession | ConvertTo-Json -Compress), [Text.UTF8Encoding]::new($false))
            $browserArguments = @('-I','-B','-u',('"' + $browserScript + '"'), '--output',
                ('"' + $browserOutput + '"'), '--external-session-file',('"' + $browserSessionFile + '"'),
                '--bundle-dir',('"' + $installDirectory + '"'), '--acceptance-driver',('"' + $driver + '"'),
                '--comparison-input',('"' + $ComparisonInputPath + '"'))
            $browserProcess = Start-Process -FilePath $browserPython -ArgumentList $browserArguments `
                -WorkingDirectory $sourceRoot -WindowStyle Hidden -PassThru `
                -RedirectStandardOutput $browserStdout -RedirectStandardError $browserStderr
            if (-not $browserProcess.WaitForExit(600 * 1000)) {
                throw 'Installed browser acceptance exceeded 600 seconds.'
            }
            $browserProcess.Refresh()
            if ($browserProcess.ExitCode -ne 0) {
                throw "Installed browser acceptance failed; inspect $browserStdout, $browserStderr and browser-report.json."
            }
            $browserReportPath = Join-Path $browserOutput 'browser-report.json'
            $browserReport = Get-Content -LiteralPath $browserReportPath -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($browserReport.status -ne 'PASS' -or
                $browserReport.windows_execution -ne 'INSTALLED_BUNDLE_BROWSER_WORKER_PASS' -or
                $browserReport.independent_viewer_check.status -ne 'PASSED' -or
                $browserReport.installed_comparison_ui.decision -ne 'NUMERICAL_PASS' -or
                -not $browserReport.installed_comparison_ui.validation_protocol_sha256) {
                throw 'Installed browser driver did not pass the map identity and preregistered comparison UI checks.'
            }

            $defaultBrowserOutput = Join-Path $evidence 'browser-default-example-acceptance'
            $defaultBrowserStdout = Join-Path $evidence 'browser-default-example.stdout.log'
            $defaultBrowserStderr = Join-Path $evidence 'browser-default-example.stderr.log'
            $defaultBrowserArguments = @('-I','-B','-u',('"' + $browserScript + '"'), '--output',
                ('"' + $defaultBrowserOutput + '"'), '--external-session-file',('"' + $browserSessionFile + '"'),
                '--default-example')
            $browserProcess = Start-Process -FilePath $browserPython -ArgumentList $defaultBrowserArguments `
                -WorkingDirectory $sourceRoot -WindowStyle Hidden -PassThru `
                -RedirectStandardOutput $defaultBrowserStdout -RedirectStandardError $defaultBrowserStderr
            if (-not $browserProcess.WaitForExit(600 * 1000)) {
                throw 'Installed default-example browser acceptance exceeded 600 seconds.'
            }
            $browserProcess.Refresh()
            if ($browserProcess.ExitCode -ne 0) {
                throw "Installed default-example browser acceptance failed; inspect $defaultBrowserStdout, $defaultBrowserStderr and browser-report.json."
            }
            $defaultBrowserReportPath = Join-Path $defaultBrowserOutput 'browser-report.json'
            $defaultBrowserReport = Get-Content -LiteralPath $defaultBrowserReportPath -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($defaultBrowserReport.status -ne 'PASS' -or
                $defaultBrowserReport.windows_execution -ne 'INSTALLED_BUNDLE_DEFAULT_EXAMPLE_BROWSER_PASS' -or
                $defaultBrowserReport.default_example_route.candidate_state -ne 'COMPLETED' -or
                $defaultBrowserReport.default_example_route.protocol_bind_calls -ne 0 -or
                $defaultBrowserReport.default_example_route.scientific_acceptance -ne $false -or
                -not $defaultBrowserReport.default_example_route.observation_exports.json.bundle_sha256 -or
                -not $defaultBrowserReport.default_example_route.observation_exports.hdf5.sha256 -or
                -not $defaultBrowserReport.default_example_route.observation_exports.csv.sha256) {
                throw 'Installed browser did not complete the untouched exploratory Fernandina route and observation exports.'
            }
            $report.browser_default_example_check = [ordered]@{
                status = 'PASSED'
                mode = 'AUTOMATED_PLAYWRIGHT'
                candidate_job_id = [string]$defaultBrowserReport.default_example_route.candidate_job_id
                candidate_state = [string]$defaultBrowserReport.default_example_route.candidate_state
                protocol_bind_calls = [int]$defaultBrowserReport.default_example_route.protocol_bind_calls
                observation_exports = $defaultBrowserReport.default_example_route.observation_exports
                scientific_acceptance = $false
            }
        }
        else {
            Write-Host 'In the opened browser: run the pinned Fernandina crop twice.'
            Write-Host 'Use labels AUDIT-A (reference 16,16) and AUDIT-B (reference 15,15); wait for both to complete.'
            Write-Host 'Open AUDIT-A result, then open AUDIT-B log. Confirm the visible map and map metadata stay on A.'
            Write-Host 'Click the visible A map. Confirm the point/time-series summary still belongs to A.'
            $answer = Read-Host 'After that visual check, type PASS'
            if ($answer -cne 'PASS') { throw 'The manual installed-browser identity check was not confirmed.' }
        }

        $jobs = Invoke-RestMethod -Uri ($origin + '/api/jobs') -WebSession $session -Headers $headers -TimeoutSec 15
        $jobA = @($jobs.jobs | Where-Object { $_.label -ceq 'AUDIT-A' -and $_.state -eq 'COMPLETED' })
        $jobB = @($jobs.jobs | Where-Object { $_.label -ceq 'AUDIT-B' -and $_.state -eq 'COMPLETED' })
        if ($jobA.Count -ne 1 -or $jobB.Count -ne 1) {
            throw 'Expected exactly one completed API job with each audit label.'
        }
        $mapA = Invoke-RestMethod -Uri ($origin + '/api/jobs/' + $jobA[0].id + '/map') -WebSession $session -Headers $headers -TimeoutSec 30
        $mapB = Invoke-RestMethod -Uri ($origin + '/api/jobs/' + $jobB[0].id + '/map') -WebSession $session -Headers $headers -TimeoutSec 30
        $maxDifference = 0.0
        for ($row = 0; $row -lt $mapA.values_mm_year.Count; $row++) {
            for ($column = 0; $column -lt $mapA.values_mm_year[$row].Count; $column++) {
                $left = $mapA.values_mm_year[$row][$column]
                $right = $mapB.values_mm_year[$row][$column]
                if ($null -ne $left -and $null -ne $right) {
                    $difference = [Math]::Abs([double]$left - [double]$right)
                    if ($difference -gt $maxDifference) { $maxDifference = $difference }
                }
            }
        }
        if ($maxDifference -le 1e-9) { throw 'The different-reference A/B jobs produced identical maps.' }
        $report.browser_two_job_check = [ordered]@{
            status = 'PASSED'
            mode = if ($null -ne $browserPython) { 'AUTOMATED_PLAYWRIGHT' } else { 'MANUAL_USER_CONFIRMED' }
            displayed_job_id = [string]$jobA[0].id
            log_job_id = [string]$jobB[0].id
            distinct_map_max_difference_mm_year = $maxDifference
            installed_ui_report = if ($null -ne $browserReport) { $browserReport.independent_viewer_check } else { $null }
            comparison_ui_report = if ($null -ne $browserReport) { $browserReport.installed_comparison_ui } else { $null }
        }
    }
    finally {
        if ($null -ne $browserProcess) {
            try {
                if (-not $browserProcess.HasExited) {
                    $browserProcess.Kill($true)
                    $browserProcess.WaitForExit(10000) | Out-Null
                }
            } catch { }
        }
        if ($null -ne $origin -and $null -ne $session) {
            try {
                Invoke-RestMethod -Uri ($origin + '/api/shutdown') -Method Post -WebSession $session `
                    -Headers @{ Origin = $origin; 'X-Insar-Request' = '1' } -ContentType 'application/json' -Body '{}' -TimeoutSec 10 | Out-Null
            } catch { }
        }
        if ($null -ne $serverProcess) {
            try {
                if (-not $serverProcess.HasExited -and -not $serverProcess.WaitForExit(30000)) {
                    $serverProcess.Kill($true)
                    $serverProcess.WaitForExit(10000) | Out-Null
                }
            } catch { }
        }
        if ($null -ne $browserSessionFile -and (Test-Path -LiteralPath $browserSessionFile)) {
            Remove-Item -LiteralPath $browserSessionFile -Force
        }
        if (Test-Path -LiteralPath $connectionFile) { Remove-Item -LiteralPath $connectionFile -Force }
    }
}

if (Test-Path -LiteralPath $evidence) { throw 'EvidenceDirectory must be a new path; no existing files will be overwritten.' }
New-Item -ItemType Directory -Path $evidence -ErrorAction Stop | Out-Null

try {
    if (-not [Environment]::Is64BitOperatingSystem -or $env:LOCALAPPDATA -eq $null) {
        throw 'Run this acceptance on a 64-bit Windows user profile.'
    }
    $build = Get-Content -LiteralPath $buildPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $sourceRoot = Split-Path -Parent (Split-Path -Parent $driver)
    Assert-SourceAndBuildIdentity $build $sourceRoot
    $installerHash = Get-Sha256 $installer
    if ($installerHash -ne $build.installer.sha256) { throw 'Installer SHA-256 differs from build-report.json.' }
    if ((Test-Path -LiteralPath $installDirectory) -or (Test-Path -LiteralPath $uninstallKey) -or
        (Test-Path -LiteralPath $userDataDirectory)) {
        throw 'Use a clean throwaway Windows user profile with no existing install or InSARMonitorDesktop data.'
    }
    $report.installer_sha256 = $installerHash
    $report.source_revision = $build.source_revision
    $report.product_version = $build.product_version

    Install-And-Verify 'first-install' $build | Out-Null
    $runtimeReport = Get-Content -LiteralPath (Join-Path $evidence 'runtime-first-install\bundle-acceptance\acceptance.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    $report.runtime_acceptance = [ordered]@{
        status = $runtimeReport.status
        launcher_path_tested = $runtimeReport.launcher_path_tested
        real_fixture = $runtimeReport.real_fixture
        direct_bundled_job = $runtimeReport.direct_bundled_job
        http_worker_job = $runtimeReport.http_worker_job
        http_viewer = $runtimeReport.http_viewer
        observation_exports = $runtimeReport.observation_exports
        validation_protocol = $runtimeReport.validation_protocol
        external_sbas_comparison = $runtimeReport.external_sbas_comparison
        comparison_input_fixture = $runtimeReport.comparison_input_fixture
    }
    Invoke-InstalledBrowserAcceptance -ComparisonInputPath $runtimeReport.comparison_input_fixture.path

    $jobsDirectory = Join-Path $userDataDirectory 'jobs'
    New-Item -ItemType Directory -Path $jobsDirectory -Force | Out-Null
    $markerPath = Join-Path $userDataDirectory 'installer-acceptance-preserve.json'
    $markerJson = [ordered]@{ schema='installer-acceptance-marker/1'; installer_sha256=$installerHash; source_revision=$build.source_revision } | ConvertTo-Json -Compress
    [IO.File]::WriteAllText($markerPath, $markerJson + "`n", [Text.UTF8Encoding]::new($false))
    $markerHash = Get-Sha256 $markerPath
    $report.user_data_marker_sha256 = $markerHash

    $uninstaller = Join-Path $installDirectory 'Uninstall.exe'
    # NSIS copies its running uninstaller to %TEMP% so it can remove the
    # installed executable. The original process exits before that copy has
    # finished, so wait for the owned installation state to disappear.
    Start-HiddenAndWait $uninstaller @('/S') $env:TEMP 600 | Out-Null
    $report.uninstall_exit_code = 0
    $uninstallDeadline = [DateTime]::UtcNow.AddSeconds(60)
    do {
        $installDirectoryExists = Test-Path -LiteralPath $installDirectory
        $uninstallRegistrationExists = Test-Path -LiteralPath $uninstallKey
        if (-not $installDirectoryExists -and -not $uninstallRegistrationExists) { break }
        if ([DateTime]::UtcNow -ge $uninstallDeadline) { break }
        Start-Sleep -Milliseconds 250
    } while ($true)
    $remainingInstallEntries = @()
    if ($installDirectoryExists) {
        $remainingInstallEntries = @(Get-ChildItem -LiteralPath $installDirectory -Force -Recurse -ErrorAction Stop |
            Select-Object -First 40 | ForEach-Object {
                [ordered]@{
                    path = [IO.Path]::GetRelativePath($installDirectory, $_.FullName)
                    kind = if ($_.PSIsContainer) { 'directory' } else { 'file' }
                }
            })
    }
    $report.uninstall_cleanup = [ordered]@{
        install_directory_exists = $installDirectoryExists
        uninstall_registration_exists = $uninstallRegistrationExists
        remaining_install_entries = $remainingInstallEntries
    }
    if ($installDirectoryExists -or $uninstallRegistrationExists) {
        throw "Silent uninstall left application files or its Windows Apps registration (directory=$installDirectoryExists; registration=$uninstallRegistrationExists)."
    }
    if (-not (Test-Path -LiteralPath $markerPath) -or (Get-Sha256 $markerPath) -ne $markerHash) {
        throw 'Uninstall removed or modified user data under LocalAppData.'
    }
    $report.user_data_preserved_after_uninstall = $true
    $report.status = 'PASSED'
}
catch {
    $report.status = 'FAILED'
    $report.error_type = $_.Exception.GetType().FullName
    $report.error = $_.Exception.Message
    throw
}
finally {
    $json = $report | ConvertTo-Json -Depth 16
    [IO.File]::WriteAllText($reportPath, $json + "`n", [Text.UTF8Encoding]::new($false))
    Write-Output ('INSTALLER_ACCEPTANCE_REPORT=' + $reportPath)
}

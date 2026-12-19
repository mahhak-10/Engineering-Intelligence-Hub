param(
    [Parameter(Mandatory=$true)][ValidatePattern('^eih-eval-[0-9a-f]{12}$')][string]$InstanceId,
    [string]$Root = 'C:\Projects\eih-live-eval',
    [string]$PythonPath = 'C:\Projects\engineering-intelligence-hub\.venv310\Scripts\python.exe',
    [string]$BaselineResultsPath
)

$ErrorActionPreference = 'Stop'
$expectedCheckpoint = '2fc9e29d82730a95f5d240c7bdc406428e80e1b2'
$toolRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$publication = '89a0b6dee9d09b81db43bbe11e345f171217d05509d9e46fb449f1ff50fb2411'
$stateDir = Join-Path $env:LOCALAPPDATA 'EIH\isolated-evaluation'
if (-not $BaselineResultsPath) { $BaselineResultsPath = Join-Path $stateDir 'results\eb1d93446823cf34' }
if (@(Get-ChildItem Env: | Where-Object {
    $_.Name -match '^(EIH_|SUPABASE|PG)' -or
    $_.Name -in @('DATABASE_URL', 'DOCKER_HOST', 'DOCKER_CONTEXT', 'PYTHONPATH', 'PYTHON_DOTENV_DISABLED')
}).Count) { throw 'Use a clean PowerShell session without staging or deployment overrides.' }

Push-Location -LiteralPath $Root
try {
    $branch = git branch --show-current
    if ($LASTEXITCODE -or $branch) { throw 'The evaluation checkout must be detached.' }
    $status = @(git status --porcelain=v1 --untracked-files=all)
    if ($LASTEXITCODE -or $status.Count) { throw 'The evaluation checkout must be clean.' }
    $checkpoint = git rev-parse HEAD
    if ($LASTEXITCODE -or $checkpoint -cne $expectedCheckpoint) {
        throw 'The evaluation checkout must match the measured baseline checkpoint.'
    }
    $env:PYTHON_DOTENV_DISABLED = '1'
    $frozen = @('--frozen-benchmark', '--isolated-evaluation', '--publication-sha256', $publication)
    $output = Join-Path $stateDir "results\probes-$InstanceId-$checkpoint"
    $reviewPath = Join-Path $output 'offline-variant-review.json'
    Push-Location -LiteralPath $toolRoot
    try {
        $probeJson = & $PythonPath -B -m evaluation.review_readonly_probes $BaselineResultsPath $output
        if ($LASTEXITCODE) { throw 'Saved baseline or probe evidence failed verification.' }
        if (-not (Test-Path -LiteralPath $reviewPath)) {
            $planJson = & $PythonPath -B -m evaluation.run_ablation @frozen --dry-run --review-content --best-mode vector --best-keyword-mode keyword --hybrid-keyword-mode legacy
            if ($LASTEXITCODE) { throw 'Offline content review failed.' }
            $plan = $planJson | Out-String | ConvertFrom-Json
            if (@($plan).Count -ne 18) { throw 'Unexpected variant count.' }
            New-Item -Path $output -ItemType Directory -Force | Out-Null
            [IO.File]::WriteAllText($reviewPath, ($planJson | Out-String))
        }
    }
    finally { Pop-Location }
    $report = $probeJson | Out-String | ConvertFrom-Json
    if (@($report.probes).Count -ne 7) { throw 'Unexpected probe count.' }
    $matrix = @($report.probes | Where-Object { $_.status -ceq 'report_missing' } |
        ForEach-Object { $_.configuration })
    if ($matrix.Count -eq 0) {
        Write-Output "All seven saved reports passed verification. Reports: $output"
        return
    }

    $record = Get-Content -LiteralPath (Join-Path $stateDir 'instance.json') -Raw | ConvertFrom-Json
    if ($record.instance_id -cne $InstanceId) { throw 'Saved instance identity does not match.' }
    $env:EIH_EVAL_ID = $InstanceId
    . (Join-Path $PSScriptRoot 'persistent_topology.ps1')
    Set-VerifiedPersistentAddress $InstanceId
    foreach ($name in @('EIH_EVAL_READER_PASSWORD', 'EIH_ISOLATED_IDENTITY_MARKER')) {
        $value = ConvertTo-SecureString -String $record.$name
        $pointer = [IntPtr]::Zero
        try {
            $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($value)
            [Environment]::SetEnvironmentVariable($name,
                [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer), 'Process')
        }
        finally {
            if ($pointer -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer) }
            $value.Dispose()
        }
    }
    $env:EIH_ISOLATED_READER_URL = 'postgresql://eih_reader:{0}@127.0.0.1:55432/eih_eval' -f (
        [Uri]::EscapeDataString($env:EIH_EVAL_READER_PASSWORD))
    [Environment]::SetEnvironmentVariable('EIH_EVAL_READER_PASSWORD', $null, 'Process')

    foreach ($probe in $matrix) {
        & $PythonPath -B -m evaluation.run_eval @frozen --mode $probe.mode --run-label $probe.label --top-k $probe.top_k --max-chunks-per-source $probe.source_cap --hybrid-keyword-mode legacy --output-dir $output
        if ($LASTEXITCODE) { throw "Reader probe failed: $($probe.label). Completed reports can be resumed." }
    }
    Write-Output "Read-only probes completed. Reports: $output"
}
finally {
    foreach ($name in @('EIH_EVAL_ID', 'EIH_EVAL_DB_IP', 'EIH_EVAL_READER_PASSWORD', 'EIH_ISOLATED_IDENTITY_MARKER',
                         'EIH_ISOLATED_READER_URL', 'PYTHON_DOTENV_DISABLED')) {
        [Environment]::SetEnvironmentVariable($name, $null, 'Process')
    }
    Pop-Location
}

param(
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-f]{40}$')][string]$Checkpoint,
    [string]$Root = 'C:\Projects\eih-live-eval',
    [string]$PythonPath = 'C:\Projects\engineering-intelligence-hub\.venv310\Scripts\python.exe',
    [string]$ApprovedPlanPath,
    [string]$ApprovePlanSha256,
    [switch]$Resumable,
    [switch]$EvaluationOnly,
    [ValidatePattern('^eih-eval-[0-9a-f]{12}$')][string]$ResumeInstanceId,
    [switch]$ValidateBeforePlan,
    [switch]$StopBaselineForPlan
)

$ErrorActionPreference = 'Stop'
$stateDir = Join-Path $env:LOCALAPPDATA 'EIH\isolated-evaluation'
$variantDir = Join-Path $stateDir 'variant-instance'
$apply = $PSBoundParameters.ContainsKey('ApprovedPlanPath') -or $PSBoundParameters.ContainsKey('ApprovePlanSha256')
$resume = $PSBoundParameters.ContainsKey('ResumeInstanceId')
if ($apply -and (-not $ApprovedPlanPath -or $ApprovePlanSha256 -cnotmatch '^[0-9a-f]{64}$')) {
    throw 'Supply the explicitly approved plan path and canonical SHA-256 together.'
}
if ($Resumable -and -not $apply) { throw 'Resumable execution requires explicit plan approval.' }
if ($EvaluationOnly -and -not $Resumable) { throw 'Evaluation-only recovery requires resumable execution.' }
if ($apply -and ($StopBaselineForPlan -or $ValidateBeforePlan)) {
    throw 'Disposable validation and the optional baseline stop belong to planning.'
}
if ($resume -and ($apply -or $StopBaselineForPlan -or $ValidateBeforePlan)) {
    throw 'Inspection resume uses only the existing running variant instance.'
}
if (@(Get-ChildItem Env: | Where-Object {
    $_.Name -match '^(EIH_|SUPABASE|PG|COMPOSE_)' -or
    $_.Name -in @('DATABASE_URL', 'DOCKER_HOST', 'DOCKER_CONTEXT', 'PYTHONPATH', 'PYTHON_DOTENV_DISABLED')
}).Count) { throw 'Use a clean PowerShell session without staging or deployment overrides.' }
$secrets = @('EIH_EVAL_READER_PASSWORD', 'EIH_ISOLATED_IDENTITY_MARKER')
if (-not $EvaluationOnly) { $secrets += 'EIH_EVAL_PUBLISHER_PASSWORD' }
$environmentNames = $secrets + @('EIH_EVAL_ID', 'EIH_EVAL_DB_IP', 'EIH_ISOLATED_PUBLISHER_URL',
    'EIH_ISOLATED_READER_URL', 'PYTHON_DOTENV_DISABLED')

Push-Location -LiteralPath $Root
try {
    $head = git rev-parse HEAD
    if ($LASTEXITCODE -or $head -cne $Checkpoint) { throw 'The variant checkout does not match the reviewed checkpoint.' }
    $branch = git branch --show-current
    if ($LASTEXITCODE -or $branch) { throw 'Use the detached variant implementation checkout.' }
    $status = @(git status --porcelain=v1 --untracked-files=all)
    if ($LASTEXITCODE -or $status.Count) { throw 'The variant evaluation checkout must be clean.' }
    $baseline = Get-Content -LiteralPath (Join-Path $stateDir 'instance.json') -Raw | ConvertFrom-Json
    $verifiedBaseline = Get-Content -LiteralPath (
        Join-Path $Root 'evaluation\summaries\isolated_baseline_2fc9e29.json') -Raw | ConvertFrom-Json
    if ($baseline.instance_id -cnotmatch '^eih-eval-[0-9a-f]{12}$' -or
        $baseline.instance_id -cne $verifiedBaseline.instance_id) {
        throw 'The saved baseline instance differs from the reviewed benchmark.'
    }
    . (Join-Path $Root 'integration\evaluation\persistent_topology.ps1')

    if (-not $apply -and -not $resume) {
        if ($StopBaselineForPlan) {
            $baselineContainer = Set-VerifiedPersistentAddress $baseline.instance_id -PassThru
            Invoke-Docker @('container', 'stop', $baselineContainer) | Out-Null
            [Environment]::SetEnvironmentVariable('EIH_EVAL_DB_IP', $null, 'Process')
        }
        if ($ValidateBeforePlan) {
            & (Join-Path $Root 'integration\evaluation\validate.ps1') -PythonPath $PythonPath -VariantsOnly
        }
        # Bootstrap refuses an occupied port and never shares the baseline volume.
        & (Join-Path $Root 'integration\evaluation\prepare_persistent.ps1') -Root $Root -PythonPath $PythonPath -VariantCheckpoint $Checkpoint
    }
    $record = Get-Content -LiteralPath (Join-Path $variantDir 'instance.json') -Raw | ConvertFrom-Json
    if ($record.instance_id -cnotmatch '^eih-eval-[0-9a-f]{12}$' -or
        $record.instance_id -ceq $baseline.instance_id) {
        throw 'The variant deployment must use its own saved instance.'
    }
    if ($resume -and $record.instance_id -cne $ResumeInstanceId) {
        throw 'The saved variant instance differs from the requested resume instance.'
    }
    Set-VerifiedPersistentAddress $record.instance_id
    $env:EIH_EVAL_ID = $record.instance_id
    $env:PYTHON_DOTENV_DISABLED = '1'
    foreach ($name in $secrets) {
        $secure = ConvertTo-SecureString -String $record.$name
        $pointer = [IntPtr]::Zero
        try {
            $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
            [Environment]::SetEnvironmentVariable($name,
                [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer), 'Process')
        }
        finally {
            if ($pointer -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer) }
            $secure.Dispose()
        }
    }
    if (-not $EvaluationOnly) {
        $env:EIH_ISOLATED_PUBLISHER_URL = 'postgresql://eih_publisher:{0}@127.0.0.1:55432/eih_eval' -f (
            [Uri]::EscapeDataString($env:EIH_EVAL_PUBLISHER_PASSWORD))
    }
    $env:EIH_ISOLATED_READER_URL = 'postgresql://eih_reader:{0}@127.0.0.1:55432/eih_eval' -f (
        [Uri]::EscapeDataString($env:EIH_EVAL_READER_PASSWORD))
    foreach ($name in @('EIH_EVAL_PUBLISHER_PASSWORD', 'EIH_EVAL_READER_PASSWORD')) {
        [Environment]::SetEnvironmentVariable($name, $null, 'Process')
    }
    $common = @('-B', '-m', 'evaluation.frozen_variant_execution', '--isolated-evaluation',
        '--baseline-instance', $baseline.instance_id)
    if ($apply) {
        $plan = (Resolve-Path -LiteralPath $ApprovedPlanPath).Path
        if ($Resumable) {
            $output = Join-Path $variantDir "results-$ApprovePlanSha256"
            $runner = Join-Path $PSScriptRoot 'resume_frozen_run.py'
            $executionFlags = @()
            if ($EvaluationOnly) { $executionFlags += '--evaluation-only' }
            & $PythonPath -B $runner --baseline-instance $baseline.instance_id --plan $plan --approve-plan-sha256 $ApprovePlanSha256 --output $output @executionFlags
            if ($LASTEXITCODE) { throw "Variant run stopped. Retained output: $output. See the diagnostic above." }
        }
        else {
            $output = Join-Path $variantDir ("results-" + $ApprovePlanSha256.Substring(0, 16) + '-' + [Guid]::NewGuid().ToString('N'))
            & $PythonPath @common --plan $plan --approve-plan-sha256 $ApprovePlanSha256 --output $output
            if ($LASTEXITCODE) { throw "Variant run failed. Retained output: $output. Inspect afresh before retrying." }
        }
        Write-Output "Variant reports: $output"
    }
    else {
        $plan = Join-Path $variantDir ("plan-" + [Guid]::NewGuid().ToString('N') + '.json')
        & $PythonPath @common --plan $plan
        if ($LASTEXITCODE) { throw "Read-only variant inspection failed (exit $LASTEXITCODE). See the diagnostic above." }
        Write-Output "Variant approval plan: $plan"
    }
}
finally {
    foreach ($name in $environmentNames) { [Environment]::SetEnvironmentVariable($name, $null, 'Process') }
    Pop-Location
}

param(
    [string]$Root = 'C:\Projects\eih-live-eval',
    [string]$PythonPath = 'C:\Projects\engineering-intelligence-hub\.venv310\Scripts\python.exe',
    [string]$ApprovedPlanPath,
    [string]$ApprovePlanSha256,
    [switch]$ResumeBaseline,
    [string]$VariantCheckpoint
)

$ErrorActionPreference = 'Stop'
$Checkpoint = '2fc9e29d82730a95f5d240c7bdc406428e80e1b2'
$Publication = '89a0b6dee9d09b81db43bbe11e345f171217d05509d9e46fb449f1ff50fb2411'
$Schema = 'bench_89a0b6dee9d09b81'
$PinnedImage = 'pgvector/pgvector:0.8.2-pg16-bookworm@sha256:6d5c7b5aa3eb2098a2365f6d8cff723fded9e0e680757908b0b144b47f9c069c'
$evaluationDir = Join-Path $Root 'integration\evaluation'
$stateDir = Join-Path $env:LOCALAPPDATA 'EIH\isolated-evaluation'
$variantMode = $PSBoundParameters.ContainsKey('VariantCheckpoint')
if ($variantMode) {
    if ($VariantCheckpoint -cnotmatch '^[0-9a-f]{40}$' -or $VariantCheckpoint -ceq $Checkpoint -or
        $ApprovedPlanPath -or $ApprovePlanSha256 -or $ResumeBaseline) {
        throw 'Variant bootstrap requires a separate implementation checkpoint and profile.'
    }
    $Checkpoint = $VariantCheckpoint
    $baselineRecord = Get-Content -LiteralPath (Join-Path $stateDir 'instance.json') -Raw | ConvertFrom-Json
    if ($baselineRecord.instance_id -cnotmatch '^eih-eval-[0-9a-f]{12}$') {
        throw 'The baseline instance record must be available.'
    }
    $stateDir = Join-Path $stateDir 'variant-instance'
}
$stateFile = Join-Path $stateDir 'instance.json'
$secretNames = @('EIH_EVAL_ADMIN_PASSWORD', 'EIH_EVAL_PUBLISHER_PASSWORD',
                 'EIH_EVAL_READER_PASSWORD', 'EIH_ISOLATED_IDENTITY_MARKER')
$EnvironmentNames = $secretNames + @('EIH_EVAL_ID', 'EIH_EVAL_DB_IP',
    'EIH_ISOLATED_PUBLISHER_URL', 'EIH_ISOLATED_READER_URL', 'PYTHON_DOTENV_DISABLED')
$approvedRun = $PSBoundParameters.ContainsKey('ApprovedPlanPath') -or
               $PSBoundParameters.ContainsKey('ApprovePlanSha256') -or $ResumeBaseline
if ($approvedRun) {
    if (-not $ApprovedPlanPath -or $ApprovePlanSha256 -cnotmatch '^[0-9a-f]{64}$') {
        throw 'Supply the reviewed plan path and its explicitly approved canonical SHA-256 together.'
    }
    $ApprovedPlanPath = (Resolve-Path -LiteralPath $ApprovedPlanPath).Path
}

if (@(Get-ChildItem Env: | Where-Object {
    $_.Name -match '^(EIH_|SUPABASE|PG|COMPOSE_)' -or
    $_.Name -in @('DATABASE_URL', 'DOCKER_HOST', 'DOCKER_CONTEXT', 'PYTHONPATH', 'PYTHON_DOTENV_DISABLED')
}).Count) { throw 'Use a clean PowerShell session without staging or deployment overrides.' }

Push-Location $Root
try {
    $head = git rev-parse HEAD
    if ($LASTEXITCODE -or $head -cne $Checkpoint) { throw 'Unexpected evaluation checkpoint.' }
    $branch = git branch --show-current
    if ($LASTEXITCODE -or $branch) { throw 'The evaluation worktree must be detached.' }
    $status = @(git status --porcelain=v1 --untracked-files=all)
    if ($LASTEXITCODE -or $status.Count) { throw 'The evaluation worktree must be clean.' }
    if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) { throw 'Approved Python was not found.' }

    # Load vetted helper definitions without running the disposable validator.
    $tokens = $null
    $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile(
        (Join-Path $evaluationDir 'validate.ps1'), [ref]$tokens, [ref]$errors)
    if ($errors.Count) { throw 'Could not parse the pinned validator.' }
    foreach ($name in @('Test-DockerResourceMissing', 'Invoke-Docker', 'New-RandomToken',
                        'Assert-ResourcesOwned', 'Wait-Healthy', 'Set-VerifiedDatabaseAddress')) {
        $definition = $ast.Find({
            param($node)
            $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -ceq $name
        }, $false)
        if ($null -eq $definition) { throw "Missing reviewed helper: $name" }
        . ([scriptblock]::Create($definition.Extent.Text))
    }
    if ((Invoke-Docker @('context', 'show')) -cne 'desktop-linux' -or
        (Invoke-Docker @('info', '--format', '{{.OSType}}')) -cne 'linux') {
        throw 'The local Docker Desktop Linux context is required.'
    }
    $endpoint = Invoke-Docker @('context', 'inspect', 'desktop-linux', '--format', '{{json .Endpoints}}') |
        Out-String | ConvertFrom-Json
    if ($endpoint.docker.Host -cne 'npipe:////./pipe/dockerDesktopLinuxEngine') {
        throw 'Docker context does not use the local Desktop Linux pipe.'
    }
    $image = Invoke-Docker @('image', 'inspect', $PinnedImage, '--format', '{{json .}}') |
        Out-String | ConvertFrom-Json
    if ($image.Os -cne 'linux' -or $image.Architecture -cne 'amd64') {
        throw 'The locally available pinned Linux/amd64 image is required.'
    }

    $firstRun = -not (Test-Path -LiteralPath $stateFile)
    if ($approvedRun -and $firstRun) { throw 'Approved publication requires the existing prepared instance.' }
    if ($firstRun) {
        New-Item -ItemType Directory -Force -Path $stateDir | Out-Null
        $record = [ordered]@{instance_id = 'eih-eval-' + [Guid]::NewGuid().ToString('N').Substring(0,12)}
        foreach ($name in $secretNames) {
            $secure = ConvertTo-SecureString (New-RandomToken) -AsPlainText -Force
            try { $record[$name] = ConvertFrom-SecureString -SecureString $secure }
            finally { $secure.Dispose() }
        }
    }
    else { $record = Get-Content -LiteralPath $stateFile -Raw | ConvertFrom-Json }
    $ComposeProject = $record.instance_id
    if ($ComposeProject -cnotmatch '^eih-eval-[0-9a-f]{12}$') { throw 'Invalid saved instance ID.' }
    if ($variantMode -and $ComposeProject -ceq $baselineRecord.instance_id) {
        throw 'Variant bootstrap cannot use the baseline volume or identity.'
    }
    $ContainerName = "$ComposeProject-db"
    $VolumeName = "$ComposeProject-data"
    $NetworkName = "${ComposeProject}_evaluation"
    $compose = @('compose', '--env-file', (Join-Path $Root 'integration\pgvector\fixture.env'),
                 '-f', (Join-Path $evaluationDir 'compose.yaml'), '--project-name', $ComposeProject)
    $before = Assert-ResourcesOwned -AllowPartial
    if ($firstRun -and ($before.Container -or $before.Network -or $before.Volume)) {
        throw 'New instance names collide with existing resources.'
    }
    if (-not $firstRun -and $null -eq $before.Volume) {
        throw 'Saved instance volume is missing. Verify the Docker context and restore the volume before retrying.'
    }
    if (-not $firstRun -and $null -eq $before.Container) {
        throw 'The saved volume exists but its owned container is missing. Resume stopped; the volume was retained.'
    }
    if (($null -eq $before.Container -or -not $before.Container.State.Running) -and
        (Test-NetConnection 127.0.0.1 -Port 55432 -InformationLevel Quiet -WarningAction SilentlyContinue)) {
        throw 'Host port 55432 is already in use.'
    }
    if ($firstRun) {
        $stream = [IO.File]::Open($stateFile, [IO.FileMode]::CreateNew)
        try {
            $bytes = [Text.Encoding]::UTF8.GetBytes(($record | ConvertTo-Json))
            $stream.Write($bytes, 0, $bytes.Length)
        }
        finally { $stream.Dispose() }
    }

    $env:EIH_EVAL_ID = $ComposeProject
    $env:PYTHON_DOTENV_DISABLED = '1'
    foreach ($name in $secretNames) {
        $secure = ConvertTo-SecureString -String $record.$name
        $ptr = [IntPtr]::Zero
        try {
            $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
            [Environment]::SetEnvironmentVariable($name,
                [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr), 'Process')
        }
        finally {
            if ($ptr -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
            $secure.Dispose()
        }
    }
    $env:EIH_ISOLATED_PUBLISHER_URL = 'postgresql://eih_publisher:{0}@127.0.0.1:55432/eih_eval' -f (
        [Uri]::EscapeDataString($env:EIH_EVAL_PUBLISHER_PASSWORD))
    $env:EIH_ISOLATED_READER_URL = 'postgresql://eih_reader:{0}@127.0.0.1:55432/eih_eval' -f (
        [Uri]::EscapeDataString($env:EIH_EVAL_READER_PASSWORD))

    if ($approvedRun) {
        # Recheck the approved file before any write path. Source travels on stdin
        # while the plan path and digest travel as ordinary native arguments.
        $reviewProbe = @'
import sys
from pathlib import Path
from evaluation import provision_staging_corpus as p

plan = p._read_object(Path(sys.argv[1]), p._MAX_PLAN_BYTES)
p._require_plan_digest(plan, sys.argv[2])
local = p._load_local(Path.cwd())
target = p.resolve_isolated_role("eih_publisher")
state, hooks = p._validate_plan(plan, local, target)
if state["kind"] != "absent" or hooks["recognized"] or hooks["relevant_enabled"]:
    raise SystemExit("The approved plan must describe an empty isolated destination with no relevant DDL hooks.")
'@
        $reviewProbe | & $PythonPath -B - $ApprovedPlanPath $ApprovePlanSha256
        if ($LASTEXITCODE) { throw 'Approved plan digest, corpus, or instance validation failed.' }
    }

    if ($firstRun) {
        Invoke-Docker ($compose + @('up', '-d', '--no-recreate', '--pull', 'never', 'db')) | Out-Null
    }
    elseif (-not $before.Container.State.Running) {
        Invoke-Docker ($compose + @('start', 'db')) | Out-Null
    }
    Wait-Healthy
    $owned = Assert-ResourcesOwned
    if ($owned.Container.Image -cne $image.Id -or $owned.Volume.Driver -cne 'local') {
        throw 'The runtime image or volume driver differs from the deployment.'
    }
    Set-VerifiedDatabaseAddress $owned.Container
    $initialize = Join-Path $evaluationDir 'initialize.py'
    for ($attempt = 1; $attempt -le 10; $attempt++) {
        & $PythonPath -B $initialize --check-ready
        $code = $LASTEXITCODE
        if ($code -eq 0) { break }
        if ($code -ne 75 -or $attempt -eq 10) { throw "Database readiness failed (exit $code)." }
        Start-Sleep -Seconds 1
    }
    if (-not $approvedRun) {
        & $PythonPath -B $initialize
        if ($LASTEXITCODE) { throw 'Isolated role and marker bootstrap failed.' }
    }
    # Send source on stdin so Windows PowerShell 5.1 never quotes Python code as a native argument.
    $readerProbe = @'
from integration.evaluation.cases import _connect

connection, _ = _connect("eih_reader")
connection.close()
print("Reader identity verified.")
'@
    $readerProbe | & $PythonPath -B -
    if ($LASTEXITCODE) { throw 'Reader identity verification failed.' }

    if ($variantMode) {
        Write-Output "Separate variant instance verified: $ComposeProject"
        return
    }
    if ($approvedRun) {
        $resultsRoot = Join-Path $stateDir 'results'
        $runDir = Join-Path $resultsRoot ($ApprovePlanSha256.Substring(0, 16))
        $bindingPath = Join-Path $runDir 'approved-plan.sha256'
        if (-not $ResumeBaseline) {
            if (Test-Path -LiteralPath $runDir) {
                throw 'This approved run already has a results directory. Verify publication, then use -ResumeBaseline.'
            }
            New-Item -ItemType Directory -Force -Path $resultsRoot | Out-Null
            New-Item -ItemType Directory -Path $runDir | Out-Null
            [IO.File]::WriteAllText($bindingPath, $ApprovePlanSha256)
            $applyJson = & $PythonPath -B -m evaluation.provision_staging_corpus --isolated-evaluation --apply --plan $ApprovedPlanPath --approve-plan-sha256 $ApprovePlanSha256
            if ($LASTEXITCODE) {
                throw 'Publication did not report success. Inspect the isolated target read-only before deciding whether to retry.'
            }
            $apply = $applyJson | Out-String | ConvertFrom-Json
            if ($apply.status -cne 'published' -or $apply.schema -cne $Schema -or
                $apply.publication_sha256 -cne $Publication -or $apply.approved_plan_sha256 -cne $ApprovePlanSha256 -or
                $apply.independent_embeddings_verified -ne $true) {
                throw 'Publication summary did not match the approved plan.'
            }
            $applyJson | Set-Content -LiteralPath (Join-Path $runDir 'publication.json') -Encoding UTF8
        }
        elseif (-not (Test-Path -LiteralPath $bindingPath -PathType Leaf) -or
                [IO.File]::ReadAllText($bindingPath) -cne $ApprovePlanSha256) {
            throw 'No existing run matches the reviewed plan digest.'
        }

        $verifiedJson = & $PythonPath -B -m evaluation.staging_preflight --isolated-evaluation --frozen-benchmark --publication-sha256 $Publication
        if ($LASTEXITCODE) { throw 'Independent reader-side publication verification failed. Baseline withheld.' }
        $verified = $verifiedJson | Out-String | ConvertFrom-Json
        if ($verified.integrity -cne 'independently_verified' -or $verified.schema -cne $Schema -or
            $verified.publication_sha256 -cne $Publication -or $verified.document_count -ne 44 -or
            $verified.active_chunk_count -ne 641 -or $verified.backup_chunk_count -ne 641 -or
            $verified.required_sources -ne 28) {
            throw 'Reader verification evidence differs from the approved publication.'
        }
        $verifiedJson | Set-Content -LiteralPath (Join-Path $runDir 'publication-verification.json') -Encoding UTF8

        $baselineDir = Join-Path $runDir 'baseline'
        $reportVersions = @{vector = 'vector_v0.0.4'; keyword = 'keyword_v0.1.0'; hybrid = 'hybrid_v0.0.1'}
        $baselineSummary = @()
        foreach ($mode in @('vector', 'keyword', 'hybrid')) {
            $receipt = Join-Path $runDir "$mode.completed"
            $reportPath = Join-Path (Join-Path $baselineDir $Schema) ($reportVersions[$mode] + '_cap2_isolated_baseline.json')
            if (Test-Path -LiteralPath $receipt) {
                if (-not (Test-Path -LiteralPath $reportPath -PathType Leaf) -or
                    [IO.File]::ReadAllText($receipt) -cne (Get-FileHash -LiteralPath $reportPath).Hash) {
                    throw "The completed $mode report is missing or its hash changed."
                }
            }
            else {
                & $PythonPath -B -m evaluation.run_eval --isolated-evaluation --frozen-benchmark --publication-sha256 $Publication --mode $mode --top-k 10 --max-chunks-per-source 2 --hybrid-keyword-mode legacy --run-label isolated_baseline --output-dir $baselineDir
                if ($LASTEXITCODE) { throw "$mode baseline failed. Use -ResumeBaseline to resume without reapplying publication." }
            }
            $report = Get-Content -LiteralPath $reportPath -Raw | ConvertFrom-Json
            if ($report.metadata.git_commit -cne $Checkpoint -or $report.metadata.retrieval_mode -cne $mode -or
                $report.metadata.benchmark.publication_sha256 -cne $Publication -or @($report.questions).Count -ne 45) {
                throw "$mode report does not match the approved benchmark."
            }
            [IO.File]::WriteAllText($receipt, (Get-FileHash -LiteralPath $reportPath).Hash)
            $baselineSummary += [ordered]@{
                mode = $mode; report = $reportPath; question_count = @($report.questions).Count
                answerable_metrics = $report.summary.answerable; latency_ms = $report.summary.latency_ms
                answerable_misses = @($report.questions | Where-Object {
                    $_.answerable -eq $true -and $null -eq $_.first_relevant_rank
                } | ForEach-Object { $_.id })
            }
        }
        $summaryPath = Join-Path $runDir 'baseline-summary.json'
        [ordered]@{instance_id = $ComposeProject; publication_sha256 = $Publication;
            approved_plan_sha256 = $ApprovePlanSha256; modes = $baselineSummary} |
            ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $summaryPath -Encoding UTF8
        [pscustomobject]@{
            InstanceId = $ComposeProject; PlanSHA256 = $ApprovePlanSha256; Schema = $Schema
            Publication = $verified.integrity; BaselineModes = 'vector, keyword, hybrid'
            ResultsDirectory = $runDir; SummaryPath = $summaryPath
        } | Format-List
        return
    }

    $planDir = Join-Path $stateDir 'plans'
    New-Item -ItemType Directory -Force -Path $planDir | Out-Null
    $planPath = Join-Path $planDir ("$ComposeProject-" + [Guid]::NewGuid().ToString('N') + '.json')
    $inspectionJson = & $PythonPath -B -m evaluation.provision_staging_corpus --isolated-evaluation --inspect-staging --plan-out $planPath
    if ($LASTEXITCODE) { throw 'Read-only corpus inspection failed.' }
    $inspection = $inspectionJson | ConvertFrom-Json
    $plan = Get-Content -LiteralPath $planPath -Raw | ConvertFrom-Json
    if ($plan.target.instance_id -cne $ComposeProject -or $plan.git_commit -cne $Checkpoint -or
        $inspection.plan_sha256 -cnotmatch '^[0-9a-f]{64}$') {
        throw 'The plan does not match the verified deployment.'
    }
    [pscustomobject]@{
        InstanceId = $ComposeProject; PlanPath = $planPath; PlanSHA256 = $inspection.plan_sha256
        Schema = $plan.schema; Destination = $inspection.destination
        Conflicts = @($plan.destination.conflicts).Count; RelevantHooks = $plan.ddl_hooks.relevant_enabled
        DocumentsToLoad = @($plan.insert_documents).Count; ChunksToLoad = @($plan.insert_chunks).Count
    } | Format-List
}
finally {
    foreach ($name in $EnvironmentNames) { [Environment]::SetEnvironmentVariable($name, $null, 'Process') }
    Pop-Location
}

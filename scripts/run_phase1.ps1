param([switch]$SkipUnitTests, [switch]$Staging, [switch]$FrozenBenchmark, [string]$PublicationSha256)

$benchmarkArgs = @()
$benchmarkSchema = $null
if ($FrozenBenchmark) {
    if (-not $Staging -or $PublicationSha256 -cne '38ed314c813d561b10ae5e7e2717d51941a8bf9b71ac41918ab3e9549d3f4721') {
        throw 'Frozen benchmark requires -Staging and the approved full publication digest.'
    }
    $benchmarkArgs = @('--frozen-benchmark','--publication-sha256',$PublicationSha256)
    $benchmarkSchema = 'bench_' + $PublicationSha256.Substring(0,16)
} elseif ($PublicationSha256) {
    throw '-PublicationSha256 requires -FrozenBenchmark.'
}

$ErrorActionPreference = 'Continue'
$previousDotenvDisabled = $env:PYTHON_DOTENV_DISABLED
$previousStagingMode = $env:EIH_STAGING_MODE
if ($Staging) {
    $env:PYTHON_DOTENV_DISABLED = '1'
}
$repoRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repoRoot '.venv310\Scripts\python.exe'
$wrapper = Join-Path $repoRoot 'scripts\run_with_timeout.py'
$stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ') + '_' + [Guid]::NewGuid().ToString('N').Substring(0,8)
$runDir = Join-Path $repoRoot "evaluation\results\phase1_$stamp"
$statusPath = Join-Path $runDir 'status.json'
$manifestPath = Join-Path $runDir 'manifest.json'
$manifest = $null
$frontend = Join-Path $repoRoot 'frontend'
$status = [ordered]@{
    started_at_utc = [DateTime]::UtcNow.ToString('o'); git_commit = $null
    working_tree_status = $null; dependency_preflight = 'not_run'
    backend_unit_tests = 'not_run'; frontend_typescript = 'not_run'
    frontend_lint = 'not_run'; frontend_playwright = 'not_run'
    staging_target_preflight = 'not_run'; database_preflight = 'not_run'; retrieval_evaluation = 'not_run'
    ablation = 'not_run'; output_paths = [ordered]@{ run_directory = $runDir; status = $statusPath }
    failure_reason = $null
}

function Save-Status {
    if (-not (Test-Path -LiteralPath $runDir)) { New-Item -ItemType Directory -Path $runDir -Force | Out-Null }
    $status.updated_at_utc = [DateTime]::UtcNow.ToString('o')
    $status | ConvertTo-Json -Depth 16 | Set-Content -LiteralPath $statusPath -Encoding utf8
}

function Set-SkippedAfterFailure([string[]]$Fields, [string]$Reason) {
    foreach ($field in $Fields) {
        if ($status[$field] -eq 'not_run') { $status[$field] = "skipped: $Reason" }
    }
    Save-Status
}

function Invoke-CommandBounded {
    param([string]$Exe, [string[]]$Arguments, [string]$WorkingDirectory = $repoRoot,
          [int]$TimeoutSeconds = 300)
    Push-Location $WorkingDirectory
    try {
        $output = @(& $python $wrapper --timeout-seconds $TimeoutSeconds -- $Exe @Arguments 2>&1 | ForEach-Object { "$($_)" })
        $code = $LASTEXITCODE
    } finally { Pop-Location }
    return [pscustomobject]@{ exit_code = $code; output = $output }
}

function Invoke-Recorded {
    param([string]$Field, [string]$Exe, [string[]]$Arguments,
          [string]$WorkingDirectory = $repoRoot, [int]$TimeoutSeconds = 300)
    $result = Invoke-CommandBounded -Exe $Exe -Arguments $Arguments -WorkingDirectory $WorkingDirectory -TimeoutSeconds $TimeoutSeconds
    $state = if ($result.exit_code -eq 0) { 'passed' } elseif ($result.exit_code -eq 124) { 'timed_out' } else { 'failed' }
    $status[$Field] = [ordered]@{ result = $state; exit_code = $result.exit_code; output = $result.output }
    Save-Status
    return $result
}

function Stop-AfterStageFailure([string]$Field, [string]$Message, [string[]]$LaterFields) {
    Set-SkippedAfterFailure -Fields $LaterFields -Reason "$Field did not pass"
    throw $Message
}

function Get-ExpectedReportName([string]$Mode, [string]$Label, [string]$HybridLabel) {
    $out = Invoke-CommandBounded -Exe $python -Arguments @('-c',
        'import sys; from evaluation.run_eval import expected_report_filename; print(expected_report_filename(sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4] or None))',
        $Mode, '2', $Label, $HybridLabel) -TimeoutSeconds 30
    if ($out.exit_code -ne 0) { throw "Could not compute expected report name: $($out.output -join "`n")" }
    return ($out.output | Where-Object { $_ -match '\.json$' } | Select-Object -Last 1).Trim()
}

function Get-ExpectedProvenance([string]$Mode) {
    $code = 'import json,sys; from evaluation.run_eval import sha256_file, expected_embedding_model; print(json.dumps({"corpus_sha256":sha256_file(sys.argv[2]),"corrections_sha256":sha256_file(sys.argv[3]),"embedding_model":expected_embedding_model(sys.argv[1])}))'
    $out = Invoke-CommandBounded -Exe $python -Arguments @('-c',$code,$Mode,'data/chunks.jsonl','evaluation/corrections_v0.1.json') -TimeoutSeconds 30
    if ($out.exit_code -ne 0) { throw "Could not compute report provenance: $($out.output -join "`n")" }
    $line = $out.output | Where-Object { $_ -match '^\{' } | Select-Object -Last 1
    if (-not $line) { throw 'Provenance helper returned no JSON.' }
    return $line | ConvertFrom-Json -ErrorAction Stop
}

function Add-ManifestEntry([object]$Entry) {
    $manifest.runs = @($manifest.runs) + @($Entry)
    $manifest | ConvertTo-Json -Depth 16 | Set-Content -LiteralPath $manifestPath -Encoding utf8
}

function Validate-EvaluationReport([string]$Path, [string]$Mode, [string]$Label, [string]$Commit, [int]$SourceCap, [string]$HybridLeg, [object]$ExpectedProvenance) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf) -or $Path.EndsWith('.progress.json')) {
        throw "Expected completed report does not exist: $Path"
    }
    $validationArgs = @('-m','evaluation.run_ablation','--validate-report',$Path,'--validate-mode',$Mode,
        '--validate-label',$Label,'--validate-commit',$Commit,'--validate-source-cap',[string]$SourceCap,
        '--validate-corpus-sha256',[string]$ExpectedProvenance.corpus_sha256,
        '--validate-corrections-sha256',[string]$ExpectedProvenance.corrections_sha256,
        '--validate-embedding-model',[string]$ExpectedProvenance.embedding_model)
    $validationArgs += $benchmarkArgs
    if ($Mode -eq 'hybrid') { $validationArgs += @('--hybrid-keyword-mode',$HybridLeg) }
    $result = Invoke-CommandBounded -Exe $python -Arguments $validationArgs -TimeoutSeconds 30
    if ($result.exit_code -ne 0) { throw "Report validation failed: $($result.output -join "`n")" }
}

try {
    Save-Status
    Set-Location $repoRoot
    if (-not (Test-Path -LiteralPath $python)) { throw "Missing required Python environment: $python" }
    $head = Invoke-CommandBounded -Exe 'git.exe' -Arguments @('rev-parse','HEAD') -TimeoutSeconds 30
    if ($head.exit_code -ne 0) { throw 'Could not determine Git HEAD.' }
    $status.git_commit = ($head.output | Select-Object -Last 1).Trim()
    $gitStatus = Invoke-CommandBounded -Exe 'git.exe' -Arguments @('status','--porcelain') -TimeoutSeconds 30
    if ($gitStatus.exit_code -ne 0) { throw 'Could not inspect Git working tree.' }
    $status.working_tree_status = @($gitStatus.output | Where-Object { $_ })
    Save-Status

    $dependency = Invoke-Recorded -Field dependency_preflight -Exe $python -Arguments @('-c', "import importlib.util; names=('fastapi','pg8000','onnxruntime','tokenizers','tiktoken','numpy'); missing=[n for n in names if importlib.util.find_spec(n) is None]; print('missing:', ', '.join(missing) if missing else 'none'); raise SystemExit(bool(missing))") -TimeoutSeconds 30
    if ($dependency.exit_code -ne 0) { Stop-AfterStageFailure 'dependency_preflight' 'Python dependency preflight failed.' @('backend_unit_tests','frontend_typescript','frontend_lint','frontend_playwright','database_preflight','retrieval_evaluation','ablation') }

    if ($SkipUnitTests) {
        $status.backend_unit_tests = 'skipped_by_flag'
        Save-Status
        Stop-AfterStageFailure 'backend_unit_tests' 'Backend unit tests were skipped; refusing to start evaluation.' @('frontend_typescript','frontend_lint','frontend_playwright','database_preflight','retrieval_evaluation','ablation')
    }
    $backend = Invoke-Recorded -Field backend_unit_tests -Exe $python -Arguments @('-m','pytest','-q') -TimeoutSeconds 600
    if ($backend.exit_code -ne 0) { Stop-AfterStageFailure 'backend_unit_tests' 'Backend unit tests failed; evaluation stopped.' @('frontend_typescript','frontend_lint','frontend_playwright','database_preflight','retrieval_evaluation','ablation') }

    if (-not (Test-Path (Join-Path $frontend 'node_modules'))) {
        foreach ($field in @('frontend_typescript','frontend_lint','frontend_playwright')) { $status[$field] = 'skipped_node_modules_missing' }
        Save-Status
        Stop-AfterStageFailure 'frontend_checks' 'Frontend checks were skipped because frontend/node_modules is missing.' @('database_preflight','retrieval_evaluation','ablation')
    }
    $ts = Invoke-Recorded -Field frontend_typescript -Exe 'npx.cmd' -Arguments @('tsc','--noEmit') -WorkingDirectory $frontend -TimeoutSeconds 300
    if ($ts.exit_code -ne 0) { Stop-AfterStageFailure 'frontend_typescript' 'Frontend TypeScript check failed; evaluation stopped.' @('frontend_lint','frontend_playwright','database_preflight','retrieval_evaluation','ablation') }
    $lint = Invoke-Recorded -Field frontend_lint -Exe 'npm.cmd' -Arguments @('run','lint') -WorkingDirectory $frontend -TimeoutSeconds 300
    if ($lint.exit_code -ne 0) { Stop-AfterStageFailure 'frontend_lint' 'Frontend lint failed; evaluation stopped.' @('frontend_playwright','database_preflight','retrieval_evaluation','ablation') }
    $playwright = Invoke-Recorded -Field frontend_playwright -Exe 'npm.cmd' -Arguments @('run','test:e2e') -WorkingDirectory $frontend -TimeoutSeconds 240
    if ($playwright.exit_code -ne 0) {
        if (($playwright.output -join "`n") -match 'EADDRINUSE|address already in use') { $status.frontend_playwright.result = 'failed_port_occupied'; Save-Status }
        Stop-AfterStageFailure 'frontend_playwright' 'Frontend Playwright check failed; evaluation stopped.' @('database_preflight','retrieval_evaluation','ablation')
    }

    $status.working_tree_status = @(& git status --porcelain)
    if ($status.working_tree_status.Count -gt 0) {
        $status.retrieval_evaluation = 'skipped_dirty_working_tree'
        $status.ablation = 'skipped_dirty_working_tree'
        throw 'Dirty working tree: evaluation requires a clean committed tree. No automatic commit or stash was attempted.'
    }

    if ($Staging) {
        $stagingPreflight = Invoke-Recorded -Field staging_target_preflight -Exe $python -Arguments (@('-m','evaluation.staging_preflight') + $benchmarkArgs) -TimeoutSeconds 1800
        if ($stagingPreflight.exit_code -ne 0) {
            $status.database_preflight = 'skipped_staging_target_preflight_failed'
            $status.retrieval_evaluation = 'skipped_staging_target_preflight_failed'
            $status.ablation = 'skipped_staging_target_preflight_failed'
            Save-Status
            throw 'Read-only staging target preflight failed; database evaluation was not started.'
        }
    }

    if ($FrozenBenchmark) {
        $preflightJson = $stagingPreflight.output -join "`n" | ConvertFrom-Json -ErrorAction Stop
        if ($preflightJson.integrity -ne 'independently_verified' -or
            $preflightJson.schema -cne $benchmarkSchema -or $preflightJson.publication_sha256 -cne $PublicationSha256 -or
            $preflightJson.document_count -ne 44 -or $preflightJson.active_chunk_count -ne 641 -or
            $preflightJson.backup_chunk_count -ne 641 -or $preflightJson.required_sources -ne 28) {
            throw 'Frozen benchmark preflight returned unexpected provenance or counts.'
        }
        $status.database_preflight = 'passed'
        $status.benchmark = $preflightJson
    } else {
        $dbScript = @'
import os
staging = os.environ.get('EIH_STAGING_MODE') == '1'
if staging:
    from evaluation.staging import configure_staging_database
    configure_staging_database()
from backend.db import get_connection
conn = get_connection(); cur = conn.cursor()
try:
    if staging:
        if conn.autocommit is not False:
            raise SystemExit('Expected a non-autocommit connection')
        cur.execute('SET TRANSACTION READ ONLY')
        cur.execute('SHOW transaction_read_only')
        if tuple(cur.fetchone() or ()) != ('on',):
            raise SystemExit('Expected read-only transaction')
    cur.execute('select 1'); print('select_1=', cur.fetchone()[0])
    cur.execute('select count(*) from public.chunks'); chunks = int(cur.fetchone()[0])
    cur.execute('select count(*) from public.chunks_backup_20261106'); backup = int(cur.fetchone()[0])
    print('public.chunks=', chunks); print('public.chunks_backup_20261106=', backup)
    if chunks != 641 or backup != 641: raise SystemExit('Expected both protected chunk tables to contain 641 rows')
finally:
    cur.close()
    if staging: conn.rollback()
    conn.close()
'@
        $dbScriptPath = Join-Path $runDir 'database_preflight.py'
        Set-Content -LiteralPath $dbScriptPath -Value $dbScript -Encoding utf8
        if ($Staging) { $env:EIH_STAGING_MODE = '1' }
        try {
            $db = Invoke-Recorded -Field database_preflight -Exe $python -Arguments @($dbScriptPath) -TimeoutSeconds 30
        } finally {
            if ($null -eq $previousStagingMode) { Remove-Item Env:EIH_STAGING_MODE -ErrorAction SilentlyContinue }
            else { $env:EIH_STAGING_MODE = $previousStagingMode }
        }
        if ($db.exit_code -ne 0) {
            $status.retrieval_evaluation = 'skipped_database_preflight_failed'
            $status.ablation = 'skipped_database_preflight_failed'
            throw 'Read-only database preflight failed; retrieval and ablation were not started.'
        }
    }

    $manifest = [ordered]@{ git_commit = $status.git_commit; created_at_utc = [DateTime]::UtcNow.ToString('o'); runs = @(); retrieval_status = 'running'; failure_reason = $null }
    if ($FrozenBenchmark) { $manifest.benchmark = $status.benchmark }
    $manifest | ConvertTo-Json -Depth 16 | Set-Content -LiteralPath $manifestPath -Encoding utf8
    $status.retrieval_evaluation = 'running'
    $status.output_paths.manifest = $manifestPath
    Save-Status
    $diagnosticPath = Join-Path $runDir 'keyword_match_counts.json'
    $diagnosis = Invoke-CommandBounded -Exe $python -Arguments (@('-m','evaluation.diagnose_keyword','--output',$diagnosticPath) + $benchmarkArgs) -TimeoutSeconds 300
    if ($diagnosis.exit_code -ne 0) { throw "Keyword diagnosis failed with exit code $($diagnosis.exit_code)." }
    if ($FrozenBenchmark) { $diagnosticPath = Join-Path (Join-Path $runDir $benchmarkSchema) 'keyword_match_counts.json' }
    $labels = @(
        @{ Label='vector'; Mode='vector' }, @{ Label='keyword_legacy'; Mode='keyword' },
        @{ Label='keyword_or'; Mode='keyword_or' }, @{ Label='keyword_identifier'; Mode='keyword_identifier' },
        @{ Label='keyword_combined'; Mode='keyword_combined' },
        @{ Label='hybrid_legacy'; Mode='hybrid'; Leg='legacy' }, @{ Label='hybrid_or'; Mode='hybrid'; Leg='or' },
        @{ Label='hybrid_identifier'; Mode='hybrid'; Leg='identifier' }, @{ Label='hybrid_combined'; Mode='hybrid'; Leg='combined' }
    )
    foreach ($weight in @(0.5,0.25)) { foreach ($k in @(20,60)) { $w = "$weight".Replace('.','_'); $labels += @{Label="hybrid_or_w${w}_k$k";Mode='hybrid';Leg='or';Weight=$weight;RrfK=$k} } }

    foreach ($entry in $labels) {
        $label = [string]$entry.Label
        $mode = [string]$entry.Mode
        $outDir = Join-Path $runDir "evals\$label"
        $arguments = @('-m','evaluation.run_eval','--mode',$mode,'--top-k','10','--max-chunks-per-source','2','--corrections','evaluation/corrections_v0.1.json','--output-dir',$outDir,'--run-label',$label)
        if ($Staging) { $arguments += '--staging' }
        $arguments += $benchmarkArgs
        $hybridLabel = ''
        if ($mode -eq 'hybrid') {
            $hybridLabel = $label
            $kw = if ($entry.ContainsKey('Weight')) { [string]$entry.Weight } else { '1.0' }
            $rrf = if ($entry.ContainsKey('RrfK')) { [string]$entry.RrfK } else { '60' }
            $arguments += @('--hybrid-keyword-mode',[string]$entry.Leg,'--vector-weight','1.0','--keyword-weight',$kw,'--rrf-k',$rrf,'--hybrid-label',$hybridLabel)
        }
        $expectedName = Get-ExpectedReportName -Mode $mode -Label $label -HybridLabel $hybridLabel
        $expectedProvenance = Get-ExpectedProvenance -Mode $mode
        $run = Invoke-CommandBounded -Exe $python -Arguments $arguments -TimeoutSeconds 1800
        $reportDir = if ($FrozenBenchmark) { Join-Path $outDir $benchmarkSchema } else { $outDir }
        $expectedPath = Join-Path $reportDir $expectedName
        if ($run.exit_code -ne 0) {
            Add-ManifestEntry ([ordered]@{ label=$label; mode=$mode; status='failed'; exit_code=$run.exit_code; failure_reason=($run.output -join "`n"); expected_report=$expectedPath })
            throw "Evaluation $label failed with exit code $($run.exit_code)."
        }
        try {
            Validate-EvaluationReport -Path $expectedPath -Mode $mode -Label $label -Commit $status.git_commit -SourceCap 2 -HybridLeg ([string]$entry.Leg) -ExpectedProvenance $expectedProvenance
        } catch {
            Add-ManifestEntry ([ordered]@{ label=$label; mode=$mode; status='failed'; exit_code=0; failure_reason=$_.Exception.Message; expected_report=$expectedPath })
            throw "Evaluation report validation failed for ${label}: $($_.Exception.Message)"
        }
        Add-ManifestEntry ([ordered]@{ label=$label; mode=$mode; status='complete'; exit_code=0; path=$expectedPath })
    }
    $vectorPath = ($manifest.runs | Where-Object label -eq 'vector').path
    $hybridOrPath = ($manifest.runs | Where-Object label -eq 'hybrid_or').path
    $comparisonPath = Join-Path $runDir 'vector_vs_hybrid_or.json'
    $comparisonArgs = @('-m','evaluation.compare_variant_runs','--result',"vector=$vectorPath",'--result',"hybrid_or=$hybridOrPath",'--output',$comparisonPath)
    if ($FrozenBenchmark) {
        $comparisonArgs += @('--allow-difference','mode','--allow-difference','hybrid_keyword_mode','--allow-difference','embedding_model')
    }
    $comparison = Invoke-CommandBounded -Exe $python -Arguments $comparisonArgs -TimeoutSeconds 300
    if ($comparison.exit_code -ne 0) { throw "Paired comparison failed with exit code $($comparison.exit_code)." }
    $manifest.comparison = $comparisonPath
    $manifest.retrieval_status = 'complete'
    $status.retrieval_evaluation = 'complete'; $status.output_paths.manifest = $manifestPath; $status.output_paths.diagnosis = $diagnosticPath
    Save-Status
    $summaryPath = Join-Path $runDir 'summary.md'
    $summary = Invoke-CommandBounded -Exe $python -Arguments @('-m','evaluation.summarize_phase1','--run-dir',$runDir,'--output',$summaryPath) -TimeoutSeconds 300
    if ($summary.exit_code -ne 0) { throw "Phase 1 summary failed with exit code $($summary.exit_code)." }
    if ($FrozenBenchmark) {
        $status.output_paths.summary = $summaryPath
        $status.ablation = 'blocked_pending_isolated_variant_role_and_integration'
        return
    }
    $selection = Get-Content (Join-Path $runDir 'summary.json') -Raw | ConvertFrom-Json
    $status.ablation = 'running'; Save-Status
    $ablationArgs = @('-m','evaluation.run_ablation','--best-mode',$selection.ablation_selection.mode,'--best-keyword-mode',$selection.ablation_selection.best_keyword_mode,'--hybrid-keyword-mode',$selection.ablation_selection.hybrid_keyword_mode,'--run')
    if ($Staging) { $ablationArgs += '--staging' }
    $ablationResult = Invoke-CommandBounded -Exe $python -Arguments $ablationArgs -TimeoutSeconds 43200
    $invocationLine = $ablationResult.output | Where-Object { $_ -match '^Invocation record:' } | Select-Object -Last 1
    if ($invocationLine) { $status.output_paths.ablation_invocation = $invocationLine -replace '^Invocation record:\s*','' }
    if ($ablationResult.exit_code -ne 0) { $status.ablation = if ($ablationResult.exit_code -eq 124) { 'timed_out' } else { 'failed' }; Save-Status; throw "Ablation harness failed with exit code $($ablationResult.exit_code)." }
    $status.ablation = 'complete'; Save-Status
    $finalSummary = Invoke-CommandBounded -Exe $python -Arguments @('-m','evaluation.summarize_phase1','--run-dir',$runDir,'--output',$summaryPath,'--ablation-summary','evaluation/summaries/ablation_table.json') -TimeoutSeconds 300
    if ($finalSummary.exit_code -ne 0) { throw "Final Phase 1 summary failed with exit code $($finalSummary.exit_code)." }
    $status.output_paths.summary = $summaryPath
} catch {
    if (-not $status.failure_reason) { $status.failure_reason = $_.Exception.Message }
    if ($manifest) {
        if ($manifest.retrieval_status -eq 'running') { $manifest.retrieval_status = 'failed' }
        if ($status.retrieval_evaluation -eq 'running') { $status.retrieval_evaluation = 'failed' }
        $manifest.failure_reason = $status.failure_reason
        $manifest | ConvertTo-Json -Depth 16 | Set-Content -LiteralPath $manifestPath -Encoding utf8
    }
    Write-Host "Phase 1 stopped: $($status.failure_reason)"
} finally {
    try { Save-Status } catch { Write-Host "Unable to write status report: $($_.Exception.Message)" }
    if ($Staging) {
        if ($null -eq $previousDotenvDisabled) { Remove-Item Env:PYTHON_DOTENV_DISABLED -ErrorAction SilentlyContinue }
        else { $env:PYTHON_DOTENV_DISABLED = $previousDotenvDisabled }
        if ($null -eq $previousStagingMode) { Remove-Item Env:EIH_STAGING_MODE -ErrorAction SilentlyContinue }
        else { $env:EIH_STAGING_MODE = $previousStagingMode }
    }
    Write-Host "Phase 1 status report: $statusPath"
}
if ($status.failure_reason) { exit 20 }

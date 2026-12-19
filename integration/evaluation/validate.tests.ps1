$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

# Load the runner with local command doubles. All native output comes from cmd.exe.
$runnerPath = Join-Path $PSScriptRoot 'validate.ps1'
$tokens = $null
$parseErrors = $null
$runnerAst = [System.Management.Automation.Language.Parser]::ParseFile($runnerPath, [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count) { throw ($parseErrors -join "`n") }
$rootLiteral = "'" + $PSScriptRoot.Replace("'", "''") + "'"
$runner = [scriptblock]::Create([IO.File]::ReadAllText($runnerPath).Replace('$PSScriptRoot', $rootLiteral))

function Test-NetConnection {
    [CmdletBinding()]
    param($ComputerName, $Port, $InformationLevel)
    Write-Warning 'Synthetic closed port'
    return $false
}

function docker {
    $command = $args
    $global:LASTEXITCODE = 0
    switch ($command[0]) {
        'image' {
            '{"Os":"linux","Architecture":"amd64","RepoDigests":["pgvector/pgvector@sha256:6d5c7b5aa3eb2098a2365f6d8cff723fded9e0e680757908b0b144b47f9c069c"]}'
            return
        }
        'ps' { return }
        'compose' {
            if ($command -notcontains 'up') { throw 'Unexpected Compose operation' }
            $script:startupAttempted = $true
            if ($script:scenario -eq 'StoppedDuringReadiness') { return }
            & cmd.exe /d /c 'echo synthetic startup failed 1>&2 & exit /b 17'
            return
        }
    }

    $kind = $command[0]
    $name = $command[2]
    if ($kind -notin @('container', 'volume', 'network')) { throw 'Unexpected test command' }
    if ($command[1] -eq 'rm' -and $kind -eq 'volume' -and $script:scenario -eq 'OwnedPartial') {
        $script:volumeRemoved = $true
        return
    }
    if ($command[1] -ne 'inspect') { throw 'Unexpected resource removal' }
    if ($kind -eq 'container') {
        if ($script:scenario -eq 'DaemonFailure') {
            & cmd.exe /d /c 'echo [] & echo Error response from daemon: engine unavailable 1>&2 & exit /b 1'
        } elseif ($script:scenario -eq 'WrongResource') {
            & cmd.exe /d /c 'echo [] & echo Error response from daemon: No such container: other 1>&2 & exit /b 1'
        } elseif ($script:scenario -eq 'StoppedDuringReadiness' -and $command[-1] -like '*State.Status*') {
            $script:readinessPolls++
            if ($script:readinessPolls -eq 1) {
                & cmd.exe /d /c 'echo [] & echo Error response from daemon: No such container. 1>&2 & exit /b 1'
            } else { 'exited unhealthy' }
        } else {
            & cmd.exe /d /c 'echo [] & echo Error response from daemon: No such container. 1>&2 & exit /b 1'
        }
        return
    }
    if ($kind -eq 'volume' -and $script:startupAttempted -and -not $script:volumeRemoved -and
        $script:scenario -in @('OwnedPartial', 'ForeignPartial')) {
        $owner = if ($script:scenario -eq 'OwnedPartial') { $env:EIH_EVAL_ID } else { 'foreign' }
        @{ Name = $name; Labels = @{
            'com.docker.compose.project' = $owner
            'com.docker.compose.volume' = 'evaluation_data'
        } } | ConvertTo-Json -Compress
        return
    }
    & cmd.exe /d /c "echo [] & echo Error response from daemon: No such ${kind}: $name 1>&2 & exit /b 1"
}

$cases = @(
    @{ Name = 'MissingContainer'; Startup = $true; Removed = $false; Error = 'exit code 17.*synthetic startup failed' },
    @{ Name = 'OwnedPartial'; Startup = $true; Removed = $true; Error = 'exit code 17.*synthetic startup failed' },
    @{ Name = 'ForeignPartial'; Startup = $true; Removed = $false; Error = 'exit code 17.*synthetic startup failed' },
    @{ Name = 'DaemonFailure'; Startup = $false; Removed = $false; Error = '(?s)exit code 1.*\[\].*engine unavailable' },
    @{ Name = 'WrongResource'; Startup = $false; Removed = $false; Error = '(?s)exit code 1.*\[\].*No such container: other' },
    @{ Name = 'StoppedDuringReadiness'; Startup = $true; Removed = $false; Error = 'stopped before becoming healthy' }
)
foreach ($case in $cases) {
    $script:scenario = $case.Name
    $script:startupAttempted = $false
    $script:volumeRemoved = $false
    $script:readinessPolls = 0
    $message = ''
    $warnings = @()
    try { & $runner -PythonPath "$env:SystemRoot\System32\cmd.exe" 3>&1 | ForEach-Object { $warnings += $_ } }
    catch { $message = $_.Exception.Message }
    if ($message -notmatch $case.Error -or $script:startupAttempted -ne $case.Startup -or
        $script:volumeRemoved -ne $case.Removed -or $env:EIH_EVAL_ID) {
        throw "$($case.Name) failed. Observed error: $message"
    }
    if ($case.Name -eq 'ForeignPartial' -and ($warnings -join ' ') -notmatch 'ownership changed') {
        throw 'Cleanup refusal was not reported alongside the original failure'
    }
    Write-Output "PASS $($case.Name)"
}

foreach ($fn in @('Wait-HostDatabase', 'Set-VerifiedDatabaseAddress', 'Write-StartupDiagnostics')) {
    $definition = $runnerAst.Find({
        param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $fn
    }, $true)
    . ([scriptblock]::Create($definition.Extent.Text))
}
function Start-Sleep { param($Seconds) }
function Invoke-HostDatabaseProbe {
    $script:probeCalls++
    return $script:probeCodes.Dequeue()
}

foreach ($probeCase in @(
    @{ Name = 'HostRecovers'; Codes = @(75,75,0); Calls = 3; Error = '^$' },
    @{ Name = 'HostStaysRefused'; Codes = @(75,75,75); Calls = 3; Error = 'after 3 attempts' },
    @{ Name = 'HostIdentityFailure'; Codes = @(1); Calls = 1; Error = 'authentication or identity' }
)) {
    $script:probeCalls = 0
    $script:probeCodes = New-Object 'System.Collections.Generic.Queue[int]'
    foreach ($code in $probeCase.Codes) { $script:probeCodes.Enqueue($code) }
    $message = ''
    try { Wait-HostDatabase -Attempts 3 } catch { $message = $_.Exception.Message }
    if ($script:probeCalls -ne $probeCase.Calls -or $message -notmatch $probeCase.Error) {
        throw "$($probeCase.Name) failed. Observed error: $message"
    }
    Write-Output "PASS $($probeCase.Name)"
}

$NetworkName = 'fixture_evaluation'
$container = '{"NetworkSettings":{"Networks":{"fixture_evaluation":{"IPAddress":"172.30.0.2"}},"Ports":{"5432/tcp":null}}}' | ConvertFrom-Json
try {
    Set-VerifiedDatabaseAddress $container
    throw 'Missing active loopback binding was accepted'
}
catch {
    if ($_.Exception.Message -notmatch 'required active loopback port mapping') { throw }
}
Write-Output 'PASS MissingActivePort'

$container.NetworkSettings.Ports.'5432/tcp' = @(@{HostIp='127.0.0.1'; HostPort='55432'})
$previousAddress = [Environment]::GetEnvironmentVariable('EIH_EVAL_DB_IP', 'Process')
try {
    Set-VerifiedDatabaseAddress $container
    if ($env:EIH_EVAL_DB_IP -ne '172.30.0.2') { throw 'Private database address was not bound' }
    $container.NetworkSettings.Ports.'5432/tcp'[0].HostIp = '0.0.0.0'
    try {
        Set-VerifiedDatabaseAddress $container
        throw 'Non-loopback active port was accepted'
    }
    catch {
        if ($_.Exception.Message -notmatch 'required active loopback port mapping') { throw }
    }
}
finally {
    [Environment]::SetEnvironmentVariable('EIH_EVAL_DB_IP', $previousAddress, 'Process')
}
Write-Output 'PASS LoopbackOnlyActivePort'

$ComposeProject = 'fixture'
$ContainerName = 'fixture-db'
function Invoke-Docker {
    param($Arguments, $MissingResource, [switch]$IncludeStderr)
    if ($Arguments[1] -eq 'inspect') {
        '{"Id":"fixture-id","Config":{"Labels":{"com.docker.compose.project":"fixture","com.docker.compose.service":"db"}},"State":{"Status":"running","ExitCode":0,"OOMKilled":false,"Health":{"Status":"healthy"}},"NetworkSettings":{"Ports":{"5432/tcp":[{"HostIp":"127.0.0.1","HostPort":"55432"}]}}}'
    } else {
        'FATAL: synthetic-private-log-detail'
    }
}
$diagnostics = (Write-StartupDiagnostics 3>&1) -join ' '
if ($diagnostics -notmatch '127\.0\.0\.1.*55432.*5432/tcp' -or
    $diagnostics -notmatch 'FATAL:' -or $diagnostics -match 'synthetic-private-log-detail') {
    throw 'Startup diagnostics omitted expected status or revealed raw logs'
}
Write-Output 'PASS SanitizedStartupDiagnostics'

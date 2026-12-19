param(
    [string]$PythonPath = (Join-Path $PSScriptRoot '..\..\.venv310\Scripts\python.exe'),
    [switch]$VariantsOnly
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$ComposeFile = Join-Path $PSScriptRoot 'compose.yaml'
$PinnedImage = 'pgvector/pgvector:0.8.2-pg16-bookworm@sha256:6d5c7b5aa3eb2098a2365f6d8cff723fded9e0e680757908b0b144b47f9c069c'
$ComposeProject = 'eih-eval-' + [Guid]::NewGuid().ToString('N').Substring(0, 12)
$ContainerName = "$ComposeProject-db"
$VolumeName = "$ComposeProject-data"
$NetworkName = "${ComposeProject}_evaluation"
$EnvironmentNames = @(
    'EIH_EVAL_ID', 'EIH_EVAL_ADMIN_PASSWORD', 'EIH_EVAL_PUBLISHER_PASSWORD',
    'EIH_EVAL_READER_PASSWORD', 'EIH_EVAL_DB_IP', 'EIH_ISOLATED_IDENTITY_MARKER',
    'EIH_ISOLATED_PUBLISHER_URL', 'EIH_ISOLATED_READER_URL',
    'PYTHON_DOTENV_DISABLED', 'PYTHONPATH'
)
$ForbiddenNames = @(
    'EIH_STAGING_MODE', 'EIH_STAGING_DATABASE_URL', 'EIH_STAGING_IDENTITY_MARKER',
    'DATABASE_URL', 'PGHOST', 'PGHOSTADDR', 'PGPORT', 'PGDATABASE', 'PGUSER',
    'PGPASSWORD', 'PGSERVICE', 'PGSERVICEFILE'
)
$PreviousEnvironment = @{}
$Failure = $null
$StartupAttempted = $false

function Test-DockerResourceMissing {
    param([string[]]$Arguments, [string]$Resource, [object[]]$Output)
    $kind = $Arguments[0]
    $operation = $Arguments[1]
    if ($kind -notin @('container', 'volume', 'network') -or
        $operation -notin @('inspect', 'rm') -or $Arguments[-1] -eq '' -or
        ($operation -eq 'inspect' -and $Arguments[2] -cne $Resource) -or
        ($operation -eq 'rm' -and $Arguments[-1] -cne $Resource)) {
        return $false
    }

    $stdout = @($Output | Where-Object { $_ -isnot [System.Management.Automation.ErrorRecord] -and
        -not [string]::IsNullOrWhiteSpace([string]$_) })
    $stderr = @($Output | Where-Object { $_ -is [System.Management.Automation.ErrorRecord] } |
        ForEach-Object { ([string]$_).Trim() } | Where-Object { $_ })
    if ($stderr.Count -ne 1 -or ($stdout.Count -gt 0 -and
        ($operation -ne 'inspect' -or $stdout.Count -ne 1 -or $stdout[0].Trim() -cne '[]'))) {
        return $false
    }

    $resourcePattern = [regex]::Escape($Resource)
    $prefix = '\A(?:Error(?: response from daemon)?: )?'
    if ($stderr[0] -match ($prefix + "No such (?:$kind|object):? $resourcePattern\.?\z")) {
        return $true
    }
    if ($operation -eq 'inspect' -and $stderr[0] -match ($prefix + "No such $kind\.?\z")) {
        return $true
    }
    return (($kind -eq 'network' -and $stderr[0] -match ($prefix + "network $resourcePattern not found\.?\z")) -or
        ($kind -eq 'volume' -and $stderr[0] -match ($prefix + "get ${resourcePattern}: no such volume\.?\z")))
}

function Invoke-Docker {
    param([string[]]$Arguments, [string]$MissingResource = '', [switch]$IncludeStderr)
    # Windows PowerShell 5.1 represents redirected native stderr as error records.
    $ErrorActionPreference = 'Continue'
    $global:LASTEXITCODE = $null
    $output = @(& docker @Arguments 2>&1)
    $exitCode = $global:LASTEXITCODE
    if ($exitCode -ne 0) {
        $diagnostic = ($output | ForEach-Object { [string]$_ }) -join "`n"
        if ($MissingResource -and $exitCode -eq 1 -and
            (Test-DockerResourceMissing $Arguments $MissingResource $output)) { return }
        foreach ($name in $EnvironmentNames) {
            if ($name -notmatch 'PASSWORD|MARKER|_URL$') { continue }
            $value = [Environment]::GetEnvironmentVariable($name, 'Process')
            if ($value) { $diagnostic = $diagnostic.Replace($value, '[redacted]') }
        }
        throw "Docker $($Arguments -join ' ') failed with exit code ${exitCode}. $diagnostic"
    }
    $output | Where-Object { $IncludeStderr -or $_ -isnot [System.Management.Automation.ErrorRecord] }
}

function Invoke-ValidationPython {
    param([string]$ScriptName, [string]$FailureMessage)
    $ErrorActionPreference = 'Continue'
    $global:LASTEXITCODE = $null
    $output = @(& $PythonPath (Join-Path $PSScriptRoot $ScriptName) 2>&1)
    $exitCode = $global:LASTEXITCODE
    $output | ForEach-Object { [string]$_ } | Out-Host
    if ($exitCode -ne 0) { throw "$FailureMessage (exit code $exitCode)." }
}

function New-RandomToken {
    $bytes = New-Object byte[] 32
    $generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $generator.GetBytes($bytes) } finally { $generator.Dispose() }
    return [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

function Assert-ResourcesOwned {
    param([switch]$AllowPartial)
    $containerIds = @(Invoke-Docker @('ps', '-aq', '--no-trunc', '--filter', "label=com.docker.compose.project=$ComposeProject"))
    $container = (Invoke-Docker @('container', 'inspect', $ContainerName, '--format', '{{json .}}') -MissingResource $ContainerName |
        Out-String | ConvertFrom-Json)
    if ($containerIds.Count -gt 1 -or
        ($null -eq $container -and ($containerIds.Count -ne 0 -or -not $AllowPartial)) -or
        ($null -ne $container -and ($containerIds.Count -ne 1 -or $containerIds[0] -ne $container.Id))) {
        throw 'Unexpected evaluation container inventory.'
    }
    if ($null -ne $container) {
        $labels = $container.Config.Labels
        if ($labels.'com.docker.compose.project' -ne $ComposeProject -or
            $labels.'com.docker.compose.service' -ne 'db' -or
            $container.Name -ne "/$ContainerName" -or
            $container.Config.Image -ne $PinnedImage -or
            $container.HostConfig.Privileged -ne $false) {
            throw 'Database container ownership or configuration changed; refusing cleanup.'
        }
        $binds = @($container.HostConfig.PortBindings.'5432/tcp')
        if ($binds.Count -ne 1 -or $binds[0].HostIp -ne '127.0.0.1' -or
            $binds[0].HostPort -ne '55432') {
            throw 'Database port binding changed; refusing cleanup.'
        }
        $dataMount = @($container.Mounts | Where-Object {
            $_.Type -eq 'volume' -and $_.Destination -eq '/var/lib/postgresql/data'
        })
        if ($dataMount.Count -ne 1 -or $dataMount[0].Name -ne $VolumeName) {
            throw 'Database volume ownership changed; refusing cleanup.'
        }
    }
    $volume = (Invoke-Docker @('volume', 'inspect', $VolumeName, '--format', '{{json .}}') -MissingResource $VolumeName |
        Out-String | ConvertFrom-Json)
    if (($null -eq $volume -and ($null -ne $container -or -not $AllowPartial)) -or
        ($null -ne $volume -and ($volume.Name -ne $VolumeName -or
        $volume.Labels.'com.docker.compose.project' -ne $ComposeProject -or
        $volume.Labels.'com.docker.compose.volume' -ne 'evaluation_data'))) {
        throw 'Evaluation volume ownership changed; refusing cleanup.'
    }
    $network = (Invoke-Docker @('network', 'inspect', $NetworkName, '--format', '{{json .}}') -MissingResource $NetworkName |
        Out-String | ConvertFrom-Json)
    if ($null -eq $network -and ($null -ne $container -or -not $AllowPartial)) {
        throw 'Evaluation network is missing.'
    }
    if ($null -ne $network) {
        $networkContainerIds = @()
        if ($null -ne $network.Containers) {
            $networkContainerIds = @($network.Containers.PSObject.Properties | ForEach-Object { $_.Name })
        }
        if ($network.Name -ne $NetworkName -or $network.Driver -ne 'bridge' -or
            $network.Internal -ne $false -or
            $network.Options.'com.docker.network.bridge.enable_ip_masquerade' -ne 'false' -or
            $network.Labels.'com.docker.compose.project' -ne $ComposeProject -or
            $network.Labels.'com.docker.compose.network' -ne 'evaluation' -or
            ($networkContainerIds.Count -gt 0 -and ($null -eq $container -or
            $networkContainerIds.Count -ne 1 -or $container.Id -notin $networkContainerIds)) -or
            (-not $AllowPartial -and $networkContainerIds.Count -ne 1)) {
            throw 'Evaluation network ownership or isolation changed; refusing cleanup.'
        }
    }
    return @{ Container = $container; Network = $network; Volume = $volume }
}

function Wait-Healthy {
    param([int]$TimeoutSeconds = 90)
    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
    do {
        $raw = @(Invoke-Docker @('container', 'inspect', $ContainerName, '--format',
            '{{.State.Status}}{{if .State.Health}} {{.State.Health.Status}}{{end}}') -MissingResource $ContainerName)
        if ($raw.Count -eq 1) {
            if ($raw[0] -eq 'running healthy') { return }
            if ($raw[0] -match '^(dead|exited)( |$)') {
                throw "Isolated PostgreSQL stopped before becoming healthy. Container state: $($raw[0])."
            }
        }
        Start-Sleep -Seconds 2
    } while ([DateTime]::UtcNow -lt $deadline)
    throw 'Isolated PostgreSQL did not become healthy before timeout.'
}

function Set-VerifiedDatabaseAddress {
    param($Container)
    $networks = @($Container.NetworkSettings.Networks.PSObject.Properties)
    if ($networks.Count -ne 1 -or $networks[0].Name -cne $NetworkName -or
        $networks[0].Value.IPAddress -notmatch '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.)') {
        throw 'Database container address is not a verified private IPv4 address.'
    }
    $published = @()
    if ($null -ne $Container.NetworkSettings.Ports) {
        $published = @($Container.NetworkSettings.Ports.PSObject.Properties |
            Where-Object { $null -ne $_.Value })
    }
    if ($published.Count -ne 1 -or $published[0].Name -ne '5432/tcp' -or
        @($published[0].Value).Count -ne 1 -or $published[0].Value[0].HostIp -ne '127.0.0.1' -or
        $published[0].Value[0].HostPort -ne '55432') {
        throw 'Docker did not report exactly the required active loopback port mapping.'
    }
    [Environment]::SetEnvironmentVariable('EIH_EVAL_DB_IP', $networks[0].Value.IPAddress, 'Process')
}

function Invoke-HostDatabaseProbe {
    $ErrorActionPreference = 'Continue'
    $global:LASTEXITCODE = $null
    $output = @(& $PythonPath (Join-Path $PSScriptRoot 'initialize.py') --check-ready 2>&1)
    return $global:LASTEXITCODE
}

function Wait-HostDatabase {
    param([int]$Attempts = 10)
    for ($attempt = 1; $attempt -le $Attempts; $attempt++) {
        $code = Invoke-HostDatabaseProbe
        if ($code -eq 0) { return }
        if ($code -ne 75) {
            throw "Host PostgreSQL readiness failed during authentication or identity verification (exit code $code)."
        }
        if ($attempt -lt $Attempts) { Start-Sleep -Seconds 1 }
    }
    throw "Host PostgreSQL did not accept a connection at 127.0.0.1:55432 after $Attempts attempts."
}

function Write-StartupDiagnostics {
    $WarningPreference = 'Continue'
    try {
        $info = Invoke-Docker @('container', 'inspect', $ContainerName, '--format', '{{json .}}') -MissingResource $ContainerName |
            Out-String | ConvertFrom-Json
        if ($null -eq $info) { Write-Warning 'Startup diagnostics: database container is absent.'; return }
        if ($info.Config.Labels.'com.docker.compose.project' -cne $ComposeProject -or
            $info.Config.Labels.'com.docker.compose.service' -cne 'db') {
            Write-Warning 'Startup diagnostics: database container ownership could not be verified.'
            return
        }
        $state = $info.State.Status
        if ($state -cnotin @('created','running','paused','restarting','removing','exited','dead')) { $state = 'unknown' }
        $health = 'unavailable'
        if ($info.State.PSObject.Properties['Health'] -and $info.State.Health.Status -cin @('starting','healthy','unhealthy')) {
            $health = $info.State.Health.Status
        }
        $portProperties = @()
        if ($null -ne $info.NetworkSettings.Ports) {
            $portProperties = @($info.NetworkSettings.Ports.PSObject.Properties)
        }
        $ports = @($portProperties | ForEach-Object {
            $containerPort = $_.Name
            foreach ($binding in $_.Value) {
                $ip = $null
                if ($null -ne $binding -and $containerPort -match '^\d{1,5}/(?:tcp|udp|sctp)$' -and
                    [ipaddress]::TryParse($binding.HostIp, [ref]$ip) -and $binding.HostPort -match '^\d{1,5}$') {
                    "[$ip]:$($binding.HostPort) -> $containerPort"
                }
            }
        })
        if ($ports.Count -eq 0) { $ports = @('none') }
        Write-Warning "Startup diagnostics: state=$state, health=$health, exit=$([int]$info.State.ExitCode), OOM=$([bool]$info.State.OOMKilled). Active ports: $($ports -join ', ')."
        $logs = @(Invoke-Docker @('container', 'logs', '--tail', '40', $info.Id) -IncludeStderr)
        $signals = @('database system is ready to accept connections', 'database system is starting up',
            'database system is shut down', 'FATAL:', 'PANIC:', 'could not bind')
        $observed = @($signals | Where-Object { ($logs -join "`n").Contains($_) })
        if ($observed.Count) { Write-Warning "PostgreSQL startup log signals: $($observed -join ', ')." }
    }
    catch { Write-Warning 'Some sanitized startup diagnostics were unavailable.' }
}

Push-Location $RepoRoot
try {
    if (@(Get-ChildItem Env: | Where-Object {
        $_.Name -like 'PG*' -or $_.Name -like 'EIH_STAGING_*' -or
        $_.Name -like 'SUPABASE*' -or $_.Name -eq 'DATABASE_URL'
    }).Count -gt 0) {
        throw 'Staging or inherited database environment is present; clear it before running this fixture.'
    }
    foreach ($name in $ForbiddenNames) {
        if ($null -ne [Environment]::GetEnvironmentVariable($name, 'Process')) {
            throw 'Staging or inherited database environment is present; clear it before running this fixture.'
        }
    }
    foreach ($name in $EnvironmentNames) {
        $oldValue = [Environment]::GetEnvironmentVariable($name, 'Process')
        if ($null -ne $oldValue) {
            throw 'A fixture configuration variable is already set; use a clean PowerShell process.'
        }
        $PreviousEnvironment[$name] = $oldValue
    }
    if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
        throw 'The configured Python 3.10 interpreter was not found.'
    }
    if (Test-NetConnection -ComputerName 127.0.0.1 -Port 55432 -InformationLevel Quiet -WarningAction SilentlyContinue) {
        throw 'Port 55432 is already in use; refusing to connect to an existing database.'
    }

    $imageJson = (Invoke-Docker @('image', 'inspect', $PinnedImage, '--format', '{{json .}}') | Out-String) | ConvertFrom-Json
    if ($imageJson.Os -ne 'linux' -or $imageJson.Architecture -ne 'amd64' -or
        -not (@($imageJson.RepoDigests) -contains 'pgvector/pgvector@sha256:6d5c7b5aa3eb2098a2365f6d8cff723fded9e0e680757908b0b144b47f9c069c')) {
        throw 'The exact pinned Linux/amd64 pgvector image is not available locally.'
    }
    foreach ($resource in @(
        @('container', $ContainerName), @('volume', $VolumeName), @('network', $NetworkName)
    )) {
        $probe = @(Invoke-Docker @($resource[0], 'inspect', $resource[1]) -MissingResource $resource[1])
        if ($probe.Count -gt 0) { throw 'A generated fixture resource name already exists; refusing to reuse it.' }
    }

    $evalPassword = New-RandomToken
    $publisherPassword = New-RandomToken
    $readerPassword = New-RandomToken
    $identityMarker = New-RandomToken
    $encodedPublisher = [Uri]::EscapeDataString($publisherPassword)
    $encodedReader = [Uri]::EscapeDataString($readerPassword)
    [Environment]::SetEnvironmentVariable('EIH_EVAL_ID', $ComposeProject, 'Process')
    [Environment]::SetEnvironmentVariable('EIH_EVAL_ADMIN_PASSWORD', $evalPassword, 'Process')
    [Environment]::SetEnvironmentVariable('EIH_EVAL_PUBLISHER_PASSWORD', $publisherPassword, 'Process')
    [Environment]::SetEnvironmentVariable('EIH_EVAL_READER_PASSWORD', $readerPassword, 'Process')
    [Environment]::SetEnvironmentVariable('EIH_ISOLATED_IDENTITY_MARKER', $identityMarker, 'Process')
    [Environment]::SetEnvironmentVariable('EIH_ISOLATED_PUBLISHER_URL', "postgresql://eih_publisher:$encodedPublisher@127.0.0.1:55432/eih_eval", 'Process')
    [Environment]::SetEnvironmentVariable('EIH_ISOLATED_READER_URL', "postgresql://eih_reader:$encodedReader@127.0.0.1:55432/eih_eval", 'Process')
    [Environment]::SetEnvironmentVariable('PYTHON_DOTENV_DISABLED', '1', 'Process')
    [Environment]::SetEnvironmentVariable('PYTHONPATH', $RepoRoot, 'Process')

    $StartupAttempted = $true
    Invoke-Docker @('compose', '--project-name', $ComposeProject, '-f', $ComposeFile, 'up', '-d', 'db') | Out-Null
    Wait-Healthy
    $owned = Assert-ResourcesOwned
    Set-VerifiedDatabaseAddress $owned.Container
    Wait-HostDatabase

    Invoke-ValidationPython 'initialize.py' 'Initial isolated role and identity bootstrap failed'
    Invoke-ValidationPython 'initialize.py' 'Repeated isolated bootstrap verification failed'

    Invoke-Docker @('compose', '--project-name', $ComposeProject, '-f', $ComposeFile, 'restart', 'db') | Out-Null
    Wait-Healthy
    $owned = Assert-ResourcesOwned
    Set-VerifiedDatabaseAddress $owned.Container
    Wait-HostDatabase
    Invoke-ValidationPython 'initialize.py' 'Persistent-volume identity verification after restart failed'
    if ($VariantsOnly) {
        Invoke-ValidationPython 'variant_cases.py' 'Synthetic variant PostgreSQL cases failed'
    }
    else {
        Invoke-ValidationPython 'cases.py' 'Synthetic PostgreSQL integration cases failed'
    }
    Write-Host 'Isolated PostgreSQL validation passed.'
}
catch {
    $Failure = $_
    if ($StartupAttempted) { Write-StartupDiagnostics }
}
finally {
    if ($StartupAttempted) {
        try {
            $owned = Assert-ResourcesOwned -AllowPartial
            if ($null -ne $owned.Container) {
                Invoke-Docker @('container', 'rm', '-f', $owned.Container.Id) -MissingResource $owned.Container.Id | Out-Null
            }
            if ($null -ne $owned.Network) {
                Invoke-Docker @('network', 'rm', $owned.Network.Id) -MissingResource $owned.Network.Id | Out-Null
            }
            if ($null -ne $owned.Volume) {
                Invoke-Docker @('volume', 'rm', $owned.Volume.Name) -MissingResource $owned.Volume.Name | Out-Null
            }
            $remaining = Assert-ResourcesOwned -AllowPartial
            if ($null -ne $remaining.Container -or $null -ne $remaining.Network -or $null -ne $remaining.Volume) {
                throw 'Owned fixture cleanup could not be verified.'
            }
            Write-Host 'Verified that the evaluation container, network, and volume are absent.'
        }
        catch {
            if ($null -eq $Failure) { $Failure = $_ }
            else { Write-Warning "Cleanup for $ComposeProject failed. $($_.Exception.Message)" -WarningAction Continue }
        }
    }
    foreach ($name in $PreviousEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($name, $PreviousEnvironment[$name], 'Process')
    }
    Pop-Location
}

if ($null -ne $Failure) { throw $Failure }

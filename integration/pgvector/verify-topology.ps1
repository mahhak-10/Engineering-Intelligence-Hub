param([Parameter(Mandatory)][ValidatePattern('^eih-pg-fixture-[0-9a-f]{12}$')][string]$FixtureId)

$ErrorActionPreference = 'Stop'

function Get-DockerJson([string[]]$DockerArgs) {
    $output = & docker @DockerArgs
    if ($LASTEXITCODE -ne 0) { throw 'Docker inspection failed.' }
    return ($output | ConvertFrom-Json -ErrorAction Stop)
}

$networkName = "${FixtureId}_isolated"
$network = Get-DockerJson @('network','inspect','--format','{{json .}}',$networkName)
if ($network.Name -cne $networkName -or $network.Driver -cne 'bridge' -or
    -not $network.Internal -or $network.EnableIPv6 -or
    $network.Labels.'com.docker.compose.project' -cne $FixtureId -or
    $network.Labels.'com.docker.compose.network' -cne 'isolated') {
    throw 'Unexpected fixture network configuration.'
}
$peerNames = @($network.Containers.PSObject.Properties.Value | ForEach-Object Name | Sort-Object)
if (($peerNames -join ',') -cne "${FixtureId}-client-1,${FixtureId}-db-1") {
    throw 'Unexpected container membership on the fixture network.'
}

$expectedImages = @{
    db = 'pgvector/pgvector:0.8.2-pg16-bookworm@sha256:6d5c7b5aa3eb2098a2365f6d8cff723fded9e0e680757908b0b144b47f9c069c'
    client = 'python:3.10.22-slim-bookworm@sha256:db6ee5170ebce0f4d165af242e8e77addc08bd9ffc37e8b1815752cf027aa4f8'
}
$expectedBinds = @{
    db = @('/docker-entrypoint-initdb.d/10-fixture.sql')
    client = @(
        '/fixture/cases.py','/fixture/boundary.py','/fixture/requirements.lock','/wheels',
        '/fixture/evaluation/benchmark_publication.py','/fixture/evaluation/benchmark_corpus.py',
        '/fixture/evaluation/benchmark_routing.py','/fixture/evaluation/provision_staging_corpus.py',
        '/fixture/evaluation/staging.py','/fixture/evaluation/provenance.py',
        '/fixture/backend/db.py','/fixture/backend/retrieval.py'
    )
}
foreach ($service in 'db','client') {
    $name = "${FixtureId}-${service}-1"
    $config = Get-DockerJson @(
        'inspect','--type','container','--format',
        '{"image":{{json .Config.Image}},"user":{{json .Config.User}},"hostname":{{json .Config.Hostname}},"labels":{{json .Config.Labels}},"running":{{json .State.Running}},"networks":{{json .NetworkSettings.Networks}},"privileged":{{json .HostConfig.Privileged}},"cap_add":{{json .HostConfig.CapAdd}},"cap_drop":{{json .HostConfig.CapDrop}},"security":{{json .HostConfig.SecurityOpt}},"ports":{{json .HostConfig.PortBindings}},"mounts":{{json .Mounts}},"tmpfs":{{json .HostConfig.Tmpfs}},"read_only":{{json .HostConfig.ReadonlyRootfs}}}',
        $name
    )
    if ($config.image -cne $expectedImages[$service] -or -not $config.running -or
        $config.hostname -cne "${FixtureId}-$service" -or
        $config.labels.'com.docker.compose.project' -cne $FixtureId -or
        $config.labels.'com.docker.compose.service' -cne $service -or
        $config.privileged -or $config.cap_add -or
        $config.security -notcontains 'no-new-privileges:true' -or
        $config.ports.PSObject.Properties.Name -or
        ($config.networks.PSObject.Properties.Name -join ',') -cne $networkName) {
        throw "Unexpected fixture container configuration for $service."
    }
    $binds = @($config.mounts | Where-Object Type -eq 'bind')
    if ((($binds.Destination | Sort-Object) -join ',') -cne (($expectedBinds[$service] | Sort-Object) -join ',') -or
        @($binds | Where-Object RW).Count -or @($config.mounts | Where-Object Type -notin 'bind','tmpfs').Count) {
        throw "Unexpected fixture mounts for $service."
    }
    $tmpfsPath = if ($service -eq 'db') { '/var/lib/postgresql/data' } else { '/tmp' }
    if (($config.tmpfs.PSObject.Properties.Name -join ',') -cne $tmpfsPath) {
        throw "Unexpected fixture temporary storage for $service."
    }
    if ($service -eq 'client' -and (
        -not $config.read_only -or $config.cap_drop -notcontains 'ALL' -or $config.user -cne '65534:65534'
    )) {
        throw 'Unexpected test-client privilege configuration.'
    }
}
$databasePeer = $network.Containers.PSObject.Properties.Value | Where-Object Name -ceq "${FixtureId}-db-1"
$address = ($databasePeer.IPv4Address -split '/')[0]
if ($address -notmatch '^[0-9]+(\.[0-9]+){3}$') { throw 'Fixture database has no verified IPv4 address.' }
Write-Output $address

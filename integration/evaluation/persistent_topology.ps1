# Import only the reviewed Docker inspection functions without running the fixture.
$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile(
    (Join-Path $PSScriptRoot 'validate.ps1'), [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw 'Could not parse the reviewed Docker inspector.' }
foreach ($helperName in @('Test-DockerResourceMissing', 'Invoke-Docker',
                          'Assert-ResourcesOwned', 'Set-VerifiedDatabaseAddress')) {
    $definition = $ast.Find({
        param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
            $node.Name -ceq $helperName
    }, $false)
    if ($null -eq $definition) { throw 'A reviewed Docker inspector is missing.' }
    . ([scriptblock]::Create($definition.Extent.Text))
}

function Set-VerifiedPersistentAddress {
    param([Parameter(Mandatory=$true)][string]$InstanceId, [switch]$PassThru)
    if ($InstanceId -cnotmatch '^eih-eval-[0-9a-f]{12}$') { throw 'Invalid evaluation instance ID.' }
    $ComposeProject = $InstanceId
    $ContainerName = "$InstanceId-db"
    $NetworkName = "${InstanceId}_evaluation"
    $VolumeName = "$InstanceId-data"
    $PinnedImage = 'pgvector/pgvector:0.8.2-pg16-bookworm@sha256:6d5c7b5aa3eb2098a2365f6d8cff723fded9e0e680757908b0b144b47f9c069c'
    $EnvironmentNames = @('EIH_EVAL_ADMIN_PASSWORD', 'EIH_EVAL_PUBLISHER_PASSWORD',
        'EIH_EVAL_READER_PASSWORD', 'EIH_ISOLATED_IDENTITY_MARKER',
        'EIH_ISOLATED_PUBLISHER_URL', 'EIH_ISOLATED_READER_URL')
    if ((Invoke-Docker @('context', 'show')) -cne 'desktop-linux') {
        throw 'The local Docker Desktop Linux context is required.'
    }
    $endpoint = Invoke-Docker @('context','inspect','desktop-linux','--format','{{json .Endpoints}}') |
        Out-String | ConvertFrom-Json
    if ($endpoint.docker.Host -cne 'npipe:////./pipe/dockerDesktopLinuxEngine' -or
        (Invoke-Docker @('info', '--format', '{{.OSType}}')) -cne 'linux') {
        throw 'Docker must use the local Desktop Linux engine.'
    }
    $image = Invoke-Docker @('image','inspect',$PinnedImage,'--format','{{json .}}') |
        Out-String | ConvertFrom-Json
    $owned = Assert-ResourcesOwned
    $container = $owned.Container
    if ($image.Os -cne 'linux' -or $image.Architecture -cne 'amd64' -or
        $image.Id -cnotmatch '^sha256:[0-9a-f]{64}$' -or $container.Image -cne $image.Id -or
        $container.Id -cnotmatch '^[0-9a-f]{64}$' -or $owned.Volume.Driver -cne 'local' -or
        $container.State.Running -ne $true -or $container.State.Health.Status -cne 'healthy') {
        throw 'The owned, pinned PostgreSQL container must be running and healthy.'
    }
    $network = $container.NetworkSettings.Networks.PSObject.Properties[$NetworkName]
    $member = $owned.Network.Containers.PSObject.Properties[$container.Id]
    $address = if ($network) { $network.Value.IPAddress }
    $parsed = $null
    if ($null -eq $network -or $null -eq $member -or
        $owned.Network.Id -cnotmatch '^[0-9a-f]{64}$' -or
        $network.Value.NetworkID -cne $owned.Network.Id -or
        -not [Net.IPAddress]::TryParse($address, [ref]$parsed) -or
        $parsed.AddressFamily -ne [Net.Sockets.AddressFamily]::InterNetwork -or
        $parsed.ToString() -cne $address -or
        $member.Value.IPv4Address -cnotmatch ('^' + [regex]::Escape($address) + '/(?:[0-9]|[12][0-9]|3[0-2])$')) {
        throw 'The Docker network and container address evidence disagree.'
    }
    Set-VerifiedDatabaseAddress $container
    if ($PassThru) { return $container.Id }
}

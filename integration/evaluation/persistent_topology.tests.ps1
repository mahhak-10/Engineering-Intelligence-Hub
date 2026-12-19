$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'persistent_topology.ps1')

$instance = 'eih-eval-123456789abc'
$containerId = 'a' * 64
$networkId = 'b' * 64
$imageId = 'sha256:' + ('c' * 64)
$imageRef = 'pgvector/pgvector:0.8.2-pg16-bookworm@sha256:6d5c7b5aa3eb2098a2365f6d8cff723fded9e0e680757908b0b144b47f9c069c'
$networkName = "${instance}_evaluation"
$volumeName = "$instance-data"
$dbName = "$instance-db"
$address = '172.22.0.2'

function docker {
    $global:LASTEXITCODE = 0
    switch ($args[0]) {
        'context' {
            if ($args[1] -ceq 'show') { return 'desktop-linux' }
            return '{"docker":{"Host":"npipe:////./pipe/dockerDesktopLinuxEngine"}}'
        }
        'info' { return 'linux' }
        'image' { return (@{Id=$imageId;Os='linux';Architecture='amd64'} | ConvertTo-Json -Compress) }
        'ps' {
            $containerId
            if ($script:scenario -eq 'ExtraContainer') { 'd' * 64 }
            return
        }
        'volume' {
            return (@{Name=$volumeName; Driver='local'; Labels=@{
                'com.docker.compose.project'=$instance; 'com.docker.compose.volume'='evaluation_data'
            }} | ConvertTo-Json -Compress -Depth 6)
        }
        'network' {
            $cidr = if ($script:scenario -eq 'PeerAddress') { '172.22.0.5/16' } else { "$address/16" }
            return (@{
                Name=$networkName; Id=$networkId; Driver='bridge'; Internal=$false
                Options=@{'com.docker.network.bridge.enable_ip_masquerade'='false'}
                Containers=@{$containerId=@{IPv4Address=$cidr}}
                Labels=@{'com.docker.compose.project'=$instance; 'com.docker.compose.network'='evaluation'}
            } | ConvertTo-Json -Compress -Depth 8)
        }
        'container' {
            $runtimeImage = if ($script:scenario -eq 'WrongImage') { 'sha256:' + ('d' * 64) } else { $imageId }
            $activeHost = if ($script:scenario -eq 'PublicBinding') { '0.0.0.0' } else { '127.0.0.1' }
            $owner = if ($script:scenario -eq 'WrongOwner') { 'unrelated' } else { $instance }
            return (@{
                Id=$containerId; Name="/$dbName"; Image=$runtimeImage
                Config=@{Image=$imageRef;Labels=@{'com.docker.compose.project'=$owner; 'com.docker.compose.service'='db'}}
                HostConfig=@{Privileged=$false;PortBindings=@{'5432/tcp'=@(@{HostIp='127.0.0.1';HostPort='55432'})}}
                Mounts=@(@{Type='volume'; Destination='/var/lib/postgresql/data'; Name=$volumeName})
                State=@{Running=$true;Health=@{Status='healthy'}}
                NetworkSettings=@{
                    Networks=@{$networkName=@{IPAddress=$address;NetworkID=$networkId}}
                    Ports=@{'5432/tcp'=@(@{HostIp=$activeHost;HostPort='55432'})}
                }
            } | ConvertTo-Json -Compress -Depth 10)
        }
        default { throw 'Unexpected command double invocation.' }
    }
}

$previous = [Environment]::GetEnvironmentVariable('EIH_EVAL_DB_IP', 'Process')
try {
    $scenarios = @('Valid', 'WrongImage', 'WrongOwner', 'ExtraContainer', 'PeerAddress', 'PublicBinding')
    foreach ($script:scenario in $scenarios) {
        [Environment]::SetEnvironmentVariable('EIH_EVAL_DB_IP', $null, 'Process')
        $actual = $null
        $rejected = $false
        try { $actual = Set-VerifiedPersistentAddress -InstanceId $instance -PassThru }
        catch {
            if ($script:scenario -eq 'Valid') { throw }
            $rejected = $true
        }
        if ($script:scenario -eq 'Valid') {
            if ($actual -cne $containerId -or $env:EIH_EVAL_DB_IP -cne $address) {
                throw 'The verified private IP and container ID were not returned.'
            }
        }
        elseif (-not $rejected -or $env:EIH_EVAL_DB_IP) {
            throw "Unsafe topology was accepted: $script:scenario"
        }
    }
    Write-Output "$($scenarios.Count) persistent topology cases passed."
}
finally {
    [Environment]::SetEnvironmentVariable('EIH_EVAL_DB_IP', $previous, 'Process')
}

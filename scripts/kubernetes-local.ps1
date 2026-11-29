#requires -Version 7.0
[CmdletBinding()]
param(
    [ValidateSet('Up', 'Deploy', 'Status', 'Open', 'Check')]
    [string]$Action = 'Up',
    [ValidateRange(1024, 65535)]
    [int]$Port = 8082
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$stateDirectory = Join-Path $projectRoot 'output/kubernetes'
$kubeconfigPath = Join-Path $stateDirectory 'kubeconfig'
$overlayPath = Join-Path $projectRoot 'deploy/kubernetes/local'
$contextName = 'kind-tienda-cloud'
$namespace = 'tienda-cloud'
$kindPath = Join-Path $projectRoot 'output/tools/kind.exe'
$kindVersion = 'v0.33.0'
$kindChecksum = '4b22adaa135368c5a465d56bbd8e520cbea87272a06ca00b6078e7b81515c9fc'
$nodeImage = 'kindest/node:v1.36.4@sha256:099e049362a1526b2db71494e1947aae99bd16290d7c895f2b7ea312e3cbfaed'
New-Item -ItemType Directory -Force -Path $stateDirectory | Out-Null

function Find-Tool([string]$Name) {
    $command = Get-Command $Name -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    $candidate = Join-Path $env:LOCALAPPDATA "Programs/DockerDesktop/resources/bin/$Name.exe"
    if (Test-Path -LiteralPath $candidate) { return $candidate }
    throw "No se encontro $Name. Instala Docker Desktop con sus herramientas de linea de comandos."
}
$kubectlPath = Find-Tool 'kubectl'
$dockerPath = Find-Tool 'docker'
$kubeArguments = @('--kubeconfig', $kubeconfigPath, '--context', $contextName, '--namespace', $namespace)
function Invoke-Kube([string[]]$Arguments) {
    & $kubectlPath @kubeArguments @Arguments
    if ($LASTEXITCODE -ne 0) { throw "kubectl termino con codigo $LASTEXITCODE." }
}
function Get-KubeObject([string[]]$Arguments) {
    $text = & $kubectlPath @kubeArguments @Arguments
    if ($LASTEXITCODE -ne 0) { throw "No se pudo consultar Kubernetes (codigo $LASTEXITCODE)." }
    if (-not $text) { return $null }
    return (($text -join "`n") | ConvertFrom-Json -AsHashtable)
}
function Assert-LocalCluster {
    if (-not (Test-Path -LiteralPath $kubeconfigPath)) { throw 'Primero ejecuta este script con -Action Up.' }
    $server = & $kubectlPath @kubeArguments config view --minify -o 'jsonpath={.clusters[0].cluster.server}'
    if ($LASTEXITCODE -ne 0) { throw 'No se pudo verificar el contexto local.' }
    $uri = [uri]($server -join '')
    if ($uri.Scheme -ne 'https' -or $uri.Host -notin @('127.0.0.1', 'localhost', '[::1]')) {
        throw 'Este script solo opera sobre el cluster kind local, con API en loopback.'
    }
    $clusterLabel = & $dockerPath inspect --format '{{ index .Config.Labels "io.x-k8s.kind.cluster" }}' tienda-cloud-control-plane
    if ($LASTEXITCODE -ne 0 -or ($clusterLabel -join '') -ne 'tienda-cloud') { throw 'No se encontro el nodo de kind de Tienda Cloud. Abri Docker Desktop.' }
}
function Check-Manifests {
    $release = Get-Content -LiteralPath (Join-Path $projectRoot 'deploy/releases/450f9e5.json') -Raw | ConvertFrom-Json -AsHashtable
    $rendered = & $kubectlPath kustomize $overlayPath
    if ($LASTEXITCODE -ne 0) { throw 'No se pudieron generar los manifiestos con Kustomize.' }
    $yaml = $rendered -join "`n"
    $references = @($release.images.Values | ForEach-Object { $_.reference })
    $imageLines = [regex]::Matches($yaml, '(?m)^[ \t]+(?:-[ \t]+)?image:[ \t]+([^ \t\r\n]+)[ \t]*$')
    if ($imageLines.Count -ne 5) { throw 'Se esperaban cinco referencias: tres aplicaciones, DB y migracion.' }
    foreach ($image in $imageLines) {
        $reference = $image.Groups[1].Value
        if ($reference -notin $references -or $reference -notmatch '@sha256:[a-f0-9]{64}$') {
            throw "El manifiesto referencia una imagen ajena a la release: $reference"
        }
    }
    foreach ($service in @('catalog', 'orders', 'web', 'postgres')) {
        $expected = if ($service -eq 'postgres') { 2 } else { 1 }
        $actual = @($imageLines | Where-Object { $_.Groups[1].Value -eq $release.images[$service].reference }).Count
        if ($actual -ne $expected) { throw "Las referencias de $service no coinciden con la release." }
    }
    if ($yaml -match '(?m)^kind: Secret\s*$') { throw 'Las contrasenas no deben incluirse en los manifiestos versionados.' }
    [IO.File]::WriteAllText((Join-Path $stateDirectory 'rendered.yaml'), "$yaml`n", [Text.UTF8Encoding]::new($false))
    Write-Host "Manifiestos generados con las imagenes de $($release.source_commit)."
}
function Ensure-Kind {
    if (-not $IsWindows -or [Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne 'X64') {
        throw 'Este ayudante instala kind para Windows x64. Los manifiestos se pueden usar con kind en otros sistemas.'
    }
    $toolDirectory = Split-Path -Parent $kindPath
    New-Item -ItemType Directory -Force -Path $toolDirectory | Out-Null
    if (-not (Test-Path -LiteralPath $kindPath) -or (Get-FileHash -LiteralPath $kindPath -Algorithm SHA256).Hash.ToLowerInvariant() -ne $kindChecksum) {
        Invoke-WebRequest -Uri "https://github.com/kubernetes-sigs/kind/releases/download/$kindVersion/kind-windows-amd64" -OutFile $kindPath
    }
    if ((Get-FileHash -LiteralPath $kindPath -Algorithm SHA256).Hash.ToLowerInvariant() -ne $kindChecksum) {
        throw 'No coincide el SHA256 del ejecutable de kind.'
    }
}
function Ensure-Cluster {
    & $dockerPath info --format '{{.OSType}}' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Abri Docker Desktop y espera a que el motor Linux este listo.' }
    Ensure-Kind
    $clusters = @(& $kindPath get clusters)
    if ($LASTEXITCODE -ne 0) { throw 'No se pudo consultar kind.' }
    if ('tienda-cloud' -in $clusters) {
        Assert-LocalCluster
        return
    }
    & $kindPath create cluster --name tienda-cloud --config (Join-Path $projectRoot 'deploy/kubernetes/kind.yaml') --image $nodeImage --kubeconfig $kubeconfigPath --wait 180s
    if ($LASTEXITCODE -ne 0) { throw 'No se pudo crear el cluster de Tienda Cloud.' }
    Assert-LocalCluster
}
function Ensure-Secrets {
    $secretsPath = Join-Path $stateDirectory 'secrets.local.json'
    if (-not (Test-Path -LiteralPath $secretsPath)) {
        $existing = Get-KubeObject -Arguments @('get', 'secret', 'db-admin', '--ignore-not-found', '-o', 'json')
        if ($existing) { throw 'Ya hay credenciales en el cluster pero falta el archivo local. No se van a reemplazar por otras.' }
        $items = @()
        foreach ($name in @('db-admin', 'catalog-db', 'orders-db')) {
            $bytes = [byte[]]::new(32)
            [Security.Cryptography.RandomNumberGenerator]::Fill($bytes)
            $password = [Convert]::ToBase64String($bytes)
            $key = if ($name -eq 'db-admin') { 'POSTGRES_PASSWORD' } else { 'DB_PASSWORD' }
            $items += @{ apiVersion = 'v1'; kind = 'Secret'; type = 'Opaque';
                metadata = @{ name = $name; namespace = $namespace; labels = @{ 'app.kubernetes.io/part-of' = 'tienda-cloud' } };
                data = @{ $key = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($password)) } }
        }
        $json = @{ apiVersion = 'v1'; kind = 'List'; items = $items } | ConvertTo-Json -Depth 12
        [IO.File]::WriteAllText($secretsPath, "$json`n", [Text.UTF8Encoding]::new($false))
    }
    # Secret.data evita guardar las contrasenas en la anotacion last-applied.
    Invoke-Kube -Arguments @('apply', '--server-side', '--field-manager=tienda-cloud-local', '-f', $secretsPath)
}
function Deploy-Application {
    Assert-LocalCluster
    Check-Manifests
    Invoke-Kube -Arguments @('apply', '-k', $overlayPath, '-l', 'tienda-cloud/phase=bootstrap')
    Ensure-Secrets
    Write-Host '[1/3] Base de datos y volumen'
    Invoke-Kube -Arguments @('apply', '-k', $overlayPath, '-l', 'tienda-cloud/phase=database')
    Invoke-Kube -Arguments @('rollout', 'status', 'statefulset/db', '--timeout=240s')
    $existingJob = Get-KubeObject -Arguments @('get', 'job', 'migrate', '--ignore-not-found', '-o', 'json')
    if ($existingJob) {
        if ([int]$existingJob['status']['active'] -gt 0) { throw 'Ya hay una migracion en curso. Espera a que termine.' }
        if ($existingJob.metadata.labels['app.kubernetes.io/part-of'] -ne 'tienda-cloud') { throw 'El Job migrate no pertenece a Tienda Cloud.' }
        Invoke-Kube -Arguments @('delete', 'job', 'migrate', '--wait=true', '--timeout=30s')
    }
    Write-Host '[2/3] Migraciones versionadas'
    Invoke-Kube -Arguments @('apply', '-k', $overlayPath, '-l', 'tienda-cloud/phase=migration')
    Invoke-Kube -Arguments @('wait', '--for=condition=complete', 'job/migrate', '--timeout=180s')
    Write-Host '[3/3] APIs y web'
    Invoke-Kube -Arguments @('apply', '-k', $overlayPath, '-l', 'tienda-cloud/phase=application')
    foreach ($name in @('catalog', 'orders', 'web')) {
        Invoke-Kube -Arguments @('rollout', 'status', "deployment/$name", '--timeout=240s')
    }
}
function Show-Status {
    Assert-LocalCluster
    Invoke-Kube -Arguments @('get', 'pods,services,pvc,jobs')
}

# Un solo proceso local prepara o despliega a la vez.
$lock = $null
try {
    if ($Action -in @('Up', 'Deploy')) {
        $lock = [IO.File]::Open((Join-Path $stateDirectory 'deploy.lock'), [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
    }
    switch ($Action) {
        'Check' { Check-Manifests }
        'Up' { Ensure-Cluster; Deploy-Application; Show-Status }
        'Deploy' { Deploy-Application; Show-Status }
        'Status' { Show-Status }
        'Open' {
            Assert-LocalCluster
            Write-Host "Tienda en http://localhost:$Port . Mantene esta terminal abierta; Ctrl+C cierra el acceso."
            Invoke-Kube -Arguments @('port-forward', 'service/web', ('{0}:8080' -f $Port), '--address=127.0.0.1')
        }
    }
} finally {
    if ($lock) { $lock.Dispose() }
}

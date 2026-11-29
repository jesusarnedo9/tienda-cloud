#requires -Version 7.0
[CmdletBinding()]
param([ValidateRange(1024, 65535)][int]$Port = 18082)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$stateDirectory = Join-Path $projectRoot 'output/kubernetes'
$kubeconfigPath = Join-Path $stateDirectory 'kubeconfig'
$kubectlCommand = Get-Command kubectl -ErrorAction SilentlyContinue
$kubectlPath = if ($kubectlCommand) { $kubectlCommand.Source } else { Join-Path $env:LOCALAPPDATA 'Programs/DockerDesktop/resources/bin/kubectl.exe' }
if (-not (Test-Path -LiteralPath $kubeconfigPath)) { throw 'Primero levanta la tienda con kubernetes-local.ps1 -Action Up.' }
$kubeArguments = @('--kubeconfig', $kubeconfigPath, '--context', 'kind-tienda-cloud', '--namespace', 'tienda-cloud')
# Confirma el destino local antes de las pruebas que recrean pods.
& (Join-Path $PSScriptRoot 'kubernetes-local.ps1') -Action Status
if ($LASTEXITCODE -ne 0) { throw 'No se pudo verificar el cluster local.' }
function Invoke-Kube([string[]]$Arguments) {
    & $kubectlPath @kubeArguments @Arguments
    if ($LASTEXITCODE -ne 0) { throw "kubectl termino con codigo $LASTEXITCODE." }
}
function Get-KubeObject([string[]]$Arguments) {
    $text = & $kubectlPath @kubeArguments @Arguments
    if ($LASTEXITCODE -ne 0) { throw 'No se pudo consultar el cluster.' }
    if (-not $text) { return $null }
    return (($text -join "`n") | ConvertFrom-Json -AsHashtable)
}
function Wait-Json([string]$Url, [int]$Seconds = 90) {
    $deadline = [DateTime]::UtcNow.AddSeconds($Seconds)
    do {
        try { return Invoke-RestMethod -Uri $Url -TimeoutSec 5 } catch { Start-Sleep -Seconds 1 }
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "La ruta no volvio a responder: $Url"
}
function Wait-Replacement([string]$Label, [string]$PreviousUid, [int]$Replicas) {
    $deadline = [DateTime]::UtcNow.AddSeconds(180)
    do {
        $pods = Get-KubeObject -Arguments @('get', 'pods', '-l', "app.kubernetes.io/name=$Label", '-o', 'json')
        $ready = @($pods.items | Where-Object {
            $_['metadata']['uid'] -ne $PreviousUid -and -not $_['metadata']['deletionTimestamp'] -and
            @($_['status']['conditions'] | Where-Object { $null -ne $_ -and $_['type'] -eq 'Ready' -and $_['status'] -eq 'True' }).Count -eq 1
        })
        if ($ready.Count -eq $Replicas) { return $ready }
        Start-Sleep -Seconds 1
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "No se recuperaron las $Replicas replicas de $Label."
}
function Assert-Equal($Actual, $Expected, [string]$Description) {
    if ($Actual -ne $Expected) { throw "$Description. Esperado: $Expected; obtenido: $Actual" }
}

$forward = $null
try {
    $forward = Start-Process -FilePath $kubectlPath -ArgumentList (@('--kubeconfig', ('"{0}"' -f $kubeconfigPath), '--context', 'kind-tienda-cloud', '--namespace', 'tienda-cloud',
        'port-forward', 'service/web', ('{0}:8080' -f $Port), '--address=127.0.0.1')) -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $stateDirectory 'smoke-port-forward.log') -RedirectStandardError (Join-Path $stateDirectory 'smoke-port-forward.error.log')
    $base = "http://127.0.0.1:$Port"
    $health = Wait-Json -Url "$base/health" -Seconds 30
    if ($forward.HasExited) { throw 'El port-forward termino antes de la prueba. Revisa si el puerto estaba ocupado.' }
    Assert-Equal $health.status 'ok' 'La web no esta sana'
    $page = Invoke-WebRequest -Uri "$base/" -TimeoutSec 10
    Assert-Equal $page.StatusCode 200 'La web principal no responde'
    $products = Wait-Json -Url "$base/api/products?limit=100"
    $product = $products | Where-Object { $_.stock -gt 0 } | Sort-Object stock -Descending | Select-Object -First 1
    if (-not $product) { throw 'No hay productos con stock para el pedido de prueba.' }
    $beforeStock = [int]$product.stock
    $key = [guid]::NewGuid().ToString()
    $body = @{ items = @(@{ product_id = $product.id; quantity = 1 }) } | ConvertTo-Json -Depth 5 -Compress
    $headers = @{ 'Idempotency-Key' = $key }
    $created = Invoke-WebRequest -Uri "$base/api/orders" -Method Post -ContentType 'application/json' -Headers $headers -Body $body -TimeoutSec 15
    Assert-Equal $created.StatusCode 201 'El pedido nuevo debe devolver 201'
    $order = $created.Content | ConvertFrom-Json
    $saved = Wait-Json -Url "$base/api/orders/$($order.id)"
    Assert-Equal $saved.id $order.id 'El pedido no quedo guardado'
    Assert-Equal $saved.total $product.price 'El total no coincide con el precio del servidor'
    $after = Wait-Json -Url "$base/api/products/$($product.id)"
    Assert-Equal ([int]$after.stock) ($beforeStock - 1) 'El stock debe descontarse una sola vez'
    $replay = Invoke-WebRequest -Uri "$base/api/orders" -Method Post -ContentType 'application/json' -Headers $headers -Body $body -TimeoutSec 15
    Assert-Equal $replay.StatusCode 200 'Un reintento debe recuperar el pedido'
    Assert-Equal (($replay.Content | ConvertFrom-Json).id) $order.id 'El reintento creo otro pedido'
    Write-Host 'OK: web, catalogo, pedido real e idempotencia.'

    $pods = Get-KubeObject -Arguments @('get', 'pods', '-l', 'app.kubernetes.io/name=orders', '-o', 'json')
    Assert-Equal @($pods.items).Count 2 'Deben existir dos replicas de pedidos'
    $oldOrdersPod = $pods.items[0]
    Write-Host 'Recreando un pod de pedidos para verificar la recuperacion del Deployment...'
    Invoke-Kube -Arguments @('delete', 'pod', $oldOrdersPod.metadata.name, '--wait=true', '--timeout=60s')
    $newOrdersPods = @(Wait-Replacement -Label orders -PreviousUid $oldOrdersPod.metadata.uid -Replicas 2)
    $saved = Wait-Json -Url "$base/api/orders/$($order.id)"
    Assert-Equal $saved.id $order.id 'El pedido debe consultarse despues de reemplazar el pod de la API'
    Write-Host 'OK: Kubernetes repuso la replica y el pedido sigue disponible.'

    $claimBefore = Get-KubeObject -Arguments @('get', 'pvc', 'data-db-0', '-o', 'json')
    $oldDbPod = Get-KubeObject -Arguments @('get', 'pod', 'db-0', '-o', 'json')
    Write-Host 'Recreando el pod de PostgreSQL, sin borrar el volumen...'
    Invoke-Kube -Arguments @('delete', 'pod', 'db-0', '--wait=true', '--timeout=90s')
    $newDbPod = @(Wait-Replacement -Label db -PreviousUid $oldDbPod.metadata.uid -Replicas 1)[0]
    $saved = Wait-Json -Url "$base/api/orders/$($order.id)"
    Assert-Equal $saved.id $order.id 'El pedido debe persistir despues de recrear PostgreSQL'
    $after = Wait-Json -Url "$base/api/products/$($product.id)"
    Assert-Equal ([int]$after.stock) ($beforeStock - 1) 'El stock debe conservarse despues de recrear PostgreSQL'
    $claimAfter = Get-KubeObject -Arguments @('get', 'pvc', 'data-db-0', '-o', 'json')
    Assert-Equal $claimAfter.metadata.uid $claimBefore.metadata.uid 'El PVC debe ser el mismo'
    Write-Host 'OK: mismo PVC, mismo pedido y mismo stock despues de reemplazar PostgreSQL.'

    $pods = Get-KubeObject -Arguments @('get', 'pods', '-o', 'json')
    $evidence = @{ checked_at = [DateTime]::UtcNow.ToString('o'); release_commit = '450f9e55887a3fb05cba3c7128f448f622204181';
        order_id = $order.id; product_id = $product.id; stock_before = $beforeStock; stock_after = [int]$after.stock;
        checks = @('web_200', 'catalog', 'order_201', 'retry_200_same_order', 'stock_once', 'api_pod_replaced', 'db_pod_replaced', 'same_pvc', 'order_and_stock_persisted');
        orders_pod_before = $oldOrdersPod.metadata.uid; orders_pods_after = @($newOrdersPods | ForEach-Object { $_.metadata.uid });
        db_pod_before = $oldDbPod.metadata.uid; db_pod_after = $newDbPod.metadata.uid; pvc_uid = $claimAfter.metadata.uid;
        pods = @($pods.items | ForEach-Object { @{ name = $_.metadata.name; phase = $_.status.phase; images = @($_.spec.containers | ForEach-Object { $_.image }) } }) }
    $evidence | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath (Join-Path $stateDirectory 'smoke.json') -Encoding utf8
    Write-Host 'Prueba completa aprobada. Evidencia: output/kubernetes/smoke.json'
    Write-Host 'Esta prueba consumio una unidad de un producto ficticio de la tienda Kubernetes.'
} finally {
    if ($forward -and -not $forward.HasExited) {
        Stop-Process -Id $forward.Id
        $forward.WaitForExit(5000) | Out-Null
    }
}

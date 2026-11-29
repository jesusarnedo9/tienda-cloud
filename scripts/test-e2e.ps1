[CmdletBinding()]
param(
    [ValidatePattern('^tienda-cloud-e2e-[a-z0-9-]+$')]
    [string]$ProjectName = ('tienda-cloud-e2e-' + [guid]::NewGuid().ToString('N').Substring(0, 10))
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$dockerExe = (Get-Command docker -ErrorAction Stop).Source
$composeArguments = @('compose', '--project-directory', $projectRoot, '-p', $ProjectName,
    '-f', (Join-Path $projectRoot 'compose.yaml'), '-f', (Join-Path $projectRoot 'compose.e2e.yaml'))

# No reutilizar recursos previos: este script solo administra su propia prueba.
$containers = & $dockerExe ps -aq --filter "label=com.docker.compose.project=$ProjectName"
if ($LASTEXITCODE -ne 0) { throw 'No se pudo consultar Docker.' }
$volumes = & $dockerExe volume ls -q --filter "label=com.docker.compose.project=$ProjectName"
if ($LASTEXITCODE -ne 0) { throw 'No se pudieron consultar los volumenes de Docker.' }
if ($containers -or $volumes) { throw 'Ese nombre ya tiene recursos. Usa otro nombre de proyecto.' }

try {
    Write-Host "[1/3] Levantando una tienda aislada: $ProjectName"
    & $dockerExe @composeArguments config --quiet
    if ($LASTEXITCODE -ne 0) { throw 'La configuracion de la prueba no es valida.' }
    & $dockerExe @composeArguments up --build -d --wait --wait-timeout 120 web
    if ($LASTEXITCODE -ne 0) { throw 'La tienda aislada no pudo arrancar.' }

    Write-Host '[2/3] Construyendo el entorno de pruebas'
    & $dockerExe @composeArguments --profile test build web-tests
    if ($LASTEXITCODE -ne 0) { throw 'No se pudo construir la imagen de pruebas.' }

    Write-Host '[3/3] Creando y recuperando un pedido por HTTP'
    & $dockerExe @composeArguments --profile test run --no-deps --rm web-tests node --test tests/checkout.http.cjs
    if ($LASTEXITCODE -ne 0) { throw 'Fallo la prueba del pedido completo.' }
    Write-Host 'Prueba completa correcta. Los datos de tu tienda no se modificaron.'
}
finally {
    # El nombre validado es diferente de tienda-cloud y fue reservado por esta ejecucion.
    Write-Host "Retirando los recursos descartables de $ProjectName"
    & $dockerExe @composeArguments down --volumes --remove-orphans
    if ($LASTEXITCODE -ne 0) { Write-Warning "Revisar la limpieza de $ProjectName" }
}

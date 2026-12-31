param(
    [ValidateSet('Start', 'Health', 'Stop')]
    [string]$Action = 'Start',
    [switch]$Build,
    [switch]$InstallFrontend,
    [switch]$LiveModel
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
$runtime = Join-Path $root '.lab-runtime'
$processFile = Join-Path $runtime 'processes.json'
$services = @('gateway', 'redis', 'telemetry-collector', 'detection-engine', 'agent-orchestrator')
$health = [ordered]@{
    Gateway = 'http://127.0.0.1:18000/health'
    Collector = 'http://127.0.0.1:18002/health'
    Detector = 'http://127.0.0.1:18004/api/v1/health'
    Orchestrator = 'http://127.0.0.1:18005/health'
    SOC = 'http://127.0.0.1:13000/api/service-health'
    FieldSupply = 'http://127.0.0.1:13010/health'
    EmployeePortal = 'http://127.0.0.1:13020/health'
}
$compose = @('--env-file', '.lab-auth/lab.env', '-p', 'aegis-pipeline-test',
    '-f', 'infrastructure/docker/docker-compose.yml', '-f', 'infrastructure/docker/compose.pipeline-test.yml')

function Test-LabEndpoint($Name) {
    try {
        $response = Invoke-RestMethod -Uri $health[$Name] -TimeoutSec 8
        if ($Name -eq 'SOC') { return @($response | Where-Object status -ne 'online').Count -eq 0 }
        return $response.status -ne 'degraded'
    } catch { return $false }
}

function Wait-LabEndpoint($Name, $Seconds = 90) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    do {
        if (Test-LabEndpoint $Name) { Write-Output "$Name online"; return }
        Start-Sleep -Seconds 2
    } while ((Get-Date) -lt $deadline)
    throw "$Name did not become healthy at $($health[$Name])."
}

if ($Action -eq 'Health') {
    $unhealthy = @()
    foreach ($name in $health.Keys) {
        if (Test-LabEndpoint $name) { Write-Output "$name online" }
        else { Write-Output "$name unavailable"; $unhealthy += $name }
    }
    if ($unhealthy.Count) { throw "Unhealthy services: $($unhealthy -join ', ')." }
    return
}

$managed = @()
if (Test-Path -LiteralPath $processFile) {
    $managed = @(Get-Content -Raw -LiteralPath $processFile | ConvertFrom-Json)
}
if ($Action -eq 'Stop') {
    foreach ($entry in $managed) {
        $process = Get-Process -Id $entry.id -ErrorAction SilentlyContinue
        if ($process -and $process.ProcessName -eq 'node' -and $process.StartTime.ToUniversalTime().Ticks.ToString() -eq $entry.started) {
            taskkill.exe /PID $entry.id /T /F | Out-Null
            if ($LASTEXITCODE -ne 0) { throw "Could not stop the managed $($entry.name) process." }
        }
    }
    if (!(Test-Path -LiteralPath (Join-Path $root '.lab-auth/lab.env'))) { throw 'The isolated lab configuration is missing.' }
    docker compose @compose stop
    if ($LASTEXITCODE -ne 0) { throw 'Compose could not stop all isolated lab services.' }
    Write-Output 'Stopped managed host processes and isolated Compose services. Volumes are preserved.'
    return
}

node scripts/init-lab-auth.mjs
if ($LASTEXITCODE -ne 0) { throw 'Unable to initialize the laboratory account file.' }
docker version --format '{{.Server.Version}}' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Start Docker Desktop and wait for the Linux engine.' }
$env:AEGIS_SIMULATION_LAB = '1'
$env:AEGIS_ML_SHADOW = 'true'
$env:AEGIS_LAB_LLM_ENABLED = 'false'
if ($LiveModel) {
    $model = 'qwen2.5:1.5b-instruct-q2_K'
    $models = Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/tags' -TimeoutSec 8
    if ($model -notin @($models.models.name)) { throw "Install $model in the isolated Ollama container before using -LiveModel." }
    $env:AEGIS_LAB_LLM_ENABLED = 'true'
    $env:AEGIS_LAB_OLLAMA_URL = 'http://aegis-lab-ollama:11434'
    $env:AEGIS_LAB_OLLAMA_MODEL = $model
}
$buildMode = if ($Build) { '--build' } else { '--no-build' }
docker compose @compose up -d $buildMode --wait --wait-timeout 360 @services
if ($LASTEXITCODE -ne 0) { throw 'Compose startup failed. Inspect docker compose logs for this project or use -Build for a clean install.' }
foreach ($name in @('Gateway', 'Collector', 'Detector', 'Orchestrator')) { Wait-LabEndpoint $name }
node scripts/smoke-response.mjs --provision-only
if ($LASTEXITCODE -ne 0) { throw 'Fictional SOC account provisioning could not be verified.' }

$env:GATEWAY_URL = 'http://127.0.0.1:18000'
$env:TELEMETRY_COLLECTOR_URL = 'http://127.0.0.1:18002'
$env:DETECTION_ENGINE_URL = 'http://127.0.0.1:18004'
$env:AGENT_ORCHESTRATOR_URL = 'http://127.0.0.1:18005'
$env:AEGIS_COLLECTOR_URL = $env:TELEMETRY_COLLECTOR_URL
$env:NEXT_TELEMETRY_DISABLED = '1'

$next = Join-Path $root 'frontend/node_modules/next/dist/bin/next'
if (!(Test-Path -LiteralPath $next)) {
    if (!$InstallFrontend) { throw 'The frontend dependencies are missing. Rerun with -InstallFrontend.' }
    npm.cmd --prefix frontend ci
    if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }
}
New-Item -ItemType Directory -Force -Path $runtime | Out-Null
$apps = @(
    @{name='FieldSupply'; port=13010; directory='monitored-store'; arguments='server.mjs'},
    @{name='EmployeePortal'; port=13020; directory='employee-portal'; arguments='server.mjs'},
    @{name='SOC'; port=13000; directory='frontend'; arguments='node_modules/next/dist/bin/next dev --hostname 127.0.0.1 --port 13000'}
)
foreach ($app in $apps) {
    if (!(Get-NetTCPConnection -LocalPort $app.port -State Listen -ErrorAction SilentlyContinue)) {
        $launch = @{
            FilePath = (Get-Command node.exe).Source
            ArgumentList = $app.arguments
            WorkingDirectory = Join-Path $root $app.directory
            WindowStyle = 'Hidden'
            RedirectStandardOutput = Join-Path $runtime ($app.name + '.log')
            RedirectStandardError = Join-Path $runtime ($app.name + '.error.log')
        }
        $process = Start-Process @launch -PassThru
        $managed = @($managed | Where-Object name -ne $app.name)
        $managed += [pscustomobject]@{name=$app.name; id=$process.Id; started=$process.StartTime.ToUniversalTime().Ticks.ToString()}
        ConvertTo-Json -InputObject @($managed) | Set-Content -LiteralPath $processFile -Encoding UTF8
    }
    Wait-LabEndpoint $app.name
}
Write-Output 'Lab ready at http://127.0.0.1:13000.'

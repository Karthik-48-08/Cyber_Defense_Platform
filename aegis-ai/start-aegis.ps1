# start-aegis.ps1
# One-shot startup for the entire Aegis AI platform

$base = "C:\Users\MANI SHARMA\Desktop\Project-Aegis-AI-Cyber-Defense-Platform-\aegis-ai"
$shared = "$base\shared\python"

Write-Host "=== 1. Starting infra containers ===" -ForegroundColor Cyan
docker start aegis-postgres aegis-neo4j aegis-redis aegis-kafka aegis-zookeeper aegis-elasticsearch
Start-Sleep -Seconds 8

Write-Host "=== 2. Stopping any leftover jobs from previous sessions ===" -ForegroundColor Cyan
Get-Job | Stop-Job
Get-Job | Remove-Job

Write-Host "=== 3. Starting backend services ===" -ForegroundColor Cyan
Start-Job -Name "gateway"        -ScriptBlock { cd "$using:base\services\gateway";               $env:PYTHONPATH = "$using:shared;."; uvicorn app.main:app --port 8000 }
Start-Job -Name "assetdiscovery" -ScriptBlock { cd "$using:base\services\asset-discovery";        $env:PYTHONPATH = "$using:shared;."; uvicorn app.main:app --port 8001 }
Start-Job -Name "telemetry"      -ScriptBlock { cd "$using:base\services\telemetry-collector";    $env:PYTHONPATH = "$using:shared;."; uvicorn app.main:app --port 8002 }
Start-Job -Name "detection"      -ScriptBlock { cd "$using:base\services\detection-engine";       $env:PYTHONPATH = "$using:shared;."; uvicorn app.main:app --port 8004 }
Start-Job -Name "orchestrator"   -ScriptBlock { cd "$using:base\services\agent-orchestrator";     $env:PYTHONPATH = "$using:shared;."; uvicorn app.main:app --port 8005 }
Start-Job -Name "threatdefense"  -ScriptBlock { cd "$using:base\services\threat-defense-agent";   $env:PYTHONPATH = "$using:shared;."; uvicorn app.main:app --port 8006 }
Start-Job -Name "timeline"       -ScriptBlock { cd "$using:base\services\timeline_graph_service"; $env:PYTHONPATH = "$using:shared;."; uvicorn app.main:app --port 8007 }
Start-Job -Name "copilot"        -ScriptBlock { cd "$using:base\services\ai_copilot_service";     $env:PYTHONPATH = "$using:shared;."; uvicorn app.main:app --port 8008 }
Start-Job -Name "threatintel"    -ScriptBlock { cd "$using:base\services\threat-intel-service";   $env:PYTHONPATH = "$using:shared;."; uvicorn app.main:app --port 8009 }

Write-Host "=== 4. Waiting for services to bind ===" -ForegroundColor Cyan
Start-Sleep -Seconds 18
Write-Host "=== 5. Job status ===" -ForegroundColor Cyan
Get-Job

$ports = @{
    8000 = @{ name = "gateway"; path = "/health" }
    8001 = @{ name = "asset-discovery"; path = "/health" }
    8002 = @{ name = "telemetry-collector"; path = "/health" }
    8004 = @{ name = "detection-engine"; path = "/api/v1/health" }
    8005 = @{ name = "agent-orchestrator"; path = "/health" }
    8006 = @{ name = "threat-defense-agent"; path = "/health" }
    8007 = @{ name = "timeline-graph"; path = "/health" }
    8008 = @{ name = "ai-copilot"; path = "/health" }
    8009 = @{ name = "threat-intel"; path = "/health" }
}
foreach ($port in $ports.Keys | Sort-Object) {
    $name = $ports[$port].name
    $path = $ports[$port].path
    try {
        $resp = Invoke-RestMethod -Uri "http://localhost:$port$path" -TimeoutSec 3 -ErrorAction Stop
        Write-Host "[$port] $name -> OK" -ForegroundColor Green
    } catch {
        Write-Host "[$port] $name -> NO RESPONSE" -ForegroundColor Red
    }
}
Write-Host "`n=== 7. Starting frontend ===" -ForegroundColor Cyan
Write-Host "Opening a new window for the frontend dev server..."
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$base\frontend'; npm run dev"

Start-Sleep -Seconds 5
Start-Process "http://localhost:3000"

Write-Host "`n=== Done. Check the new frontend window for compile errors. ===" -ForegroundColor Cyan
Write-Host "If any job above shows crashed/no response, run: Receive-Job -Name <jobname>"
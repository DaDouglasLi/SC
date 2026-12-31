param([int]$Port = 8766, [switch]$Background)
$ErrorActionPreference = 'Stop'
$workspaceRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$servicePython = Join-Path $workspaceRoot '.local\studio\venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $servicePython)) { throw 'Run workflows/setup-service.ps1 first.' }
$env:TEMP = Join-Path $workspaceRoot '.local\tmp'
$env:TMP = $env:TEMP
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONUTF8 = '1'
$env:NODE_COMPILE_CACHE = Join-Path $workspaceRoot '.local\cache\node'
$env:LANGSMITH_TRACING = 'false'
$env:LANGCHAIN_TRACING_V2 = 'false'
Set-Location -LiteralPath $workspaceRoot
$healthUrl = "http://127.0.0.1:$Port/health"
try { $existingHealth = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 2 -ErrorAction Stop } catch { $existingHealth = $null }
if ($existingHealth) {
    if ($existingHealth.service -eq 'scvideo-studio' -and $existingHealth.interface -eq 'agent_json_v2') {
        Write-Output "Local LangGraph JSON API is already running: http://127.0.0.1:$Port"
        return
    }
    throw "Port $Port has an older/different service. Inspect its tasks and stop that service before restarting."
}
if ($Background) {
    $logs = Join-Path $workspaceRoot '.local\studio\logs'
    New-Item -ItemType Directory -Path $logs -Force | Out-Null
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $process = Start-Process -FilePath $servicePython -ArgumentList @('-X','utf8','-B','-m','pipeline.scvideo.studio.server','--port',"$Port") -WorkingDirectory $workspaceRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $logs "$stamp.out.log") -RedirectStandardError (Join-Path $logs "$stamp.err.log")
    $ready = $false
    for ($attempt = 0; $attempt -lt 20; $attempt++) {
        Start-Sleep -Milliseconds 300
        try { $health = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 1 -ErrorAction Stop } catch { $health = $null }
    if ($health -and $health.interface -eq 'agent_json_v2') { $ready = $true; break }
        if ($process.HasExited) { break }
    }
    if (-not $ready) { throw 'Production service did not become ready; inspect sc/.local/studio/logs.' }
    $process.Id | Set-Content -LiteralPath (Join-Path $workspaceRoot '.local\studio\service.pid')
    Write-Output "Started agent JSON API PID $($process.Id): http://127.0.0.1:$Port"
} else {
    & $servicePython -X utf8 -B -m pipeline.scvideo.studio.server --port $Port
    if ($LASTEXITCODE -ne 0) { throw 'Production service exited with an error.' }
}

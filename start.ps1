# Demarre MediMaint AI en local (MCP + API + interface). Ctrl+C arrete les trois services.
param([switch]$WhatsApp)     # -WhatsApp : demarre aussi le client WhatsApp (port 8020)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$env:PYTHONUTF8 = "1"
$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { uv sync }
if (-not (Test-Path "data\index_active.json")) { & $py -m scripts.setup }
else { & $py -m scripts.ingest }      # ne fait rien si l'index est a jour
if ($LASTEXITCODE -ne 0) { throw "Index indisponible : fermer l'autre instance de MediMaint, puis relancer." }
$services = @(
    @("-m", "medimaint.mcp_server"),
    @("-m", "uvicorn", "medimaint.api:app", "--port", "8010", "--log-level", "warning"),
    @("-m", "streamlit", "run", "frontend/app.py")
)
if ($WhatsApp) { $services += , @("-m", "uvicorn", "medimaint.whatsapp:app", "--port", "8020", "--log-level", "warning") }
$processes = @()
try {
    foreach ($arguments in $services) {
        $processes += Start-Process $py -ArgumentList $arguments -PassThru -NoNewWindow
    }
    Write-Host "Interface : http://127.0.0.1:8502   API : http://127.0.0.1:8010/docs"
    Start-Sleep -Seconds 6
    Start-Process "http://127.0.0.1:8502"
    while (-not ($processes | Where-Object HasExited)) { Start-Sleep -Seconds 2 }
    Write-Warning "Un service s'est arrete : voir les messages ci-dessus."
} finally {
    # /T : l'executable du venv lance un processus enfant qu'il faut aussi arreter.
    foreach ($p in $processes) { if (-not $p.HasExited) { taskkill /PID $p.Id /T /F | Out-Null } }
}

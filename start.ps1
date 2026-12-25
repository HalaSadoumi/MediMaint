# Demarre MediMaint AI en local (MCP + API, qui sert aussi l'interface web). Ctrl+C arrete les trois services.
# (Commentaires sans accents : Windows PowerShell 5.1 lit ce fichier dans l'encodage ANSI.)
# Utilisation, depuis le dossier MediMaint_AI :  .\start.ps1           (API + MCP + interface web)
#                                              .\start.ps1 -Telegram  (+ bot Telegram)
# Ouvre ensuite http://127.0.0.1:8010 dans le navigateur. Premier lancement : installation complete (long).
param([switch]$Telegram)     # -Telegram : demarre aussi le bot Telegram
# Toute erreur arrete le script au lieu de continuer silencieusement.
$ErrorActionPreference = "Stop"
# Se place dans le dossier du projet, quel que soit le dossier d'ou le script est lance.
Set-Location $PSScriptRoot
# Python en UTF-8 (accents corrects dans les messages et les fichiers).
$env:PYTHONUTF8 = "1"
$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
# Premier lancement : installe l'environnement Python et les dependances.
if (-not (Test-Path $py)) { uv sync }
# Pas encore d'index : installation complete (secrets, corpus, base, index). Sinon, simple mise a jour de l'index.
if (-not (Test-Path "data\index_active.json")) { & $py -m scripts.setup }
else { & $py -m scripts.ingest }      # ne fait rien si l'index est a jour
# Echec le plus frequent : l'index embarque est deja ouvert par une autre instance (verrou exclusif).
if ($LASTEXITCODE -ne 0) { throw "Index indisponible : fermer l'autre instance de MediMaint, puis relancer." }
# Les modeles sont alors en cache : ne pas interroger HuggingFace (un reseau instable bloquait le demarrage).
$env:HF_HUB_OFFLINE = "1"; $env:TRANSFORMERS_OFFLINE = "1"
# Services a lancer : serveur MCP (port 8766) et API + interface web (port 8010).
$services = @(
    @("-m", "medimaint.mcp_server"),
    @("-m", "uvicorn", "medimaint.api:app", "--port", "8010", "--log-level", "warning")
)
# Le bot Telegram n'ouvre aucun port : il interroge lui-meme les serveurs de Telegram.
if ($Telegram) { $services += , @("-m", "medimaint.telegram") }
$processes = @()
try {
    # Chaque service tourne dans son propre processus, dans cette meme fenetre.
    foreach ($arguments in $services) {
        # Start-Process -PassThru renvoie l'objet processus (garde pour pouvoir l'arreter a la fin).
        $processes += Start-Process $py -ArgumentList $arguments -PassThru -NoNewWindow
    }
    Write-Host "Interface : http://127.0.0.1:8010   Documentation de l'API : http://127.0.0.1:8010/docs"
    # Laisse le temps a l'API de demarrer, puis ouvre l'interface dans le navigateur.
    Start-Sleep -Seconds 8
    Start-Process "http://127.0.0.1:8010"
    # Surveille les services : si l'un s'arrete (erreur), on sort de la boucle.
    while (-not ($processes | Where-Object HasExited)) { Start-Sleep -Seconds 2 }
    Write-Warning "Un service s'est arrete : voir les messages ci-dessus."
} finally {
    # Execute aussi apres Ctrl+C : arrete proprement tous les services lances par ce script.
    # /T : l'executable du venv lance un processus enfant qu'il faut aussi arreter.
    foreach ($p in $processes) { if (-not $p.HasExited) { taskkill /PID $p.Id /T /F | Out-Null } }
}

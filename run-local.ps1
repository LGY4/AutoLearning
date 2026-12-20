# AutoLearning local launcher (NO Docker)
# Brings up: WSL PostgreSQL 16 + Redis, FastAPI backend, Vite frontend.
# Frontend: http://localhost:5173   Backend: http://localhost:8000/docs
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot

# Make ffmpeg (video) and the HF mirror (embeddings) available to child processes
$env:PATH = "C:\ffmpeg\bin;" + $env:PATH
$env:HF_ENDPOINT = "https://hf-mirror.com"
# Models are already cached locally; stay offline so loading never blocks on the network
$env:HF_HUB_OFFLINE = "1"

# --- 0) one-time file prep (fresh clone safety) ---
if (-not (Test-Path "$root\backend\alembic.ini")) {
  Copy-Item "$root\backend\alembic.ini.example" "$root\backend\alembic.ini"
}
if (-not (Test-Path "$root\backend\.env")) {
  if (Test-Path "$root\.env") { Copy-Item "$root\.env" "$root\backend\.env" }
  else { Copy-Item "$root\.env.example" "$root\.env"; Copy-Item "$root\.env.example" "$root\backend\.env" }
}

function Wait-Port([int]$port, [int]$tries = 30) {
  for ($i = 0; $i -lt $tries; $i++) {
    try { $c = New-Object Net.Sockets.TcpClient; $c.Connect('127.0.0.1', $port); $c.Close(); return $true } catch { Start-Sleep -Seconds 2 }
  }
  return $false
}

# --- 1) Database: Postgres + Redis inside WSL, kept alive in its own window ---
Write-Host "Starting WSL database..."
Start-Process powershell -ArgumentList @("-NoExit", "-Command", "wsl -d Ubuntu -u root autolearning-db")
[void](Wait-Port 5432)
Write-Host "  PostgreSQL is up on 5432."

# --- 2) Backend (FastAPI) ---
Write-Host "Starting backend..."
Start-Process powershell -ArgumentList @(
  "-NoExit", "-Command",
  "Set-Location '$root\backend'; .\.venv\Scripts\python.exe -m app.ops.start_api"
)
[void](Wait-Port 8000)
Write-Host "  Backend is up on 8000."

# --- 2b) Celery worker (async resource generation) ---
Write-Host "Starting Celery worker..."
Start-Process powershell -ArgumentList @(
  "-NoExit", "-Command",
  "Set-Location '$root\backend'; .\.venv\Scripts\python.exe -m app.ops.start_worker"
)

# --- 3) Frontend (Vite) ---
Write-Host "Starting frontend..."
Start-Process powershell -ArgumentList @(
  "-NoExit", "-Command",
  "Set-Location '$root\frontend'; node .\node_modules\vite\bin\vite.js --host 0.0.0.0 --port 5173"
)
[void](Wait-Port 5173)

Write-Host ""
Write-Host "AutoLearning is ready (PostgreSQL persistence via WSL):"
Write-Host "  Frontend: http://localhost:5173"
Write-Host "  Backend : http://localhost:8000/docs"
Write-Host "Close the four windows (or run .\stop-local.ps1) to stop."

# AutoLearning local stop script
# Stops backend (8000) + frontend (5173) processes, then stops the WSL database.
foreach ($port in 8000, 5173) {
  $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
  foreach ($c in $conns) {
    Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue
    Write-Host "Stopped process on port $port (PID $($c.OwningProcess))."
  }
}

Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
  Where-Object { $_.CommandLine -match 'app\.ops\.start_worker' } |
  ForEach-Object {
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    Write-Host "Stopped Celery worker (PID $($_.ProcessId))."
  }

wsl -d Ubuntu -u root bash -c "redis-cli shutdown nosave 2>/dev/null; pg_ctlcluster 16 main stop 2>/dev/null; pkill -f 'sleep infinity' 2>/dev/null; true"
Write-Host "Stopped WSL database (PostgreSQL + Redis)."
Write-Host "AutoLearning stopped."

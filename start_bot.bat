@echo off
cd /d "%~dp0"
echo Stopping any stale ScholarScout server on port 8765...
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }"
echo Starting ScholarScout HUD at http://127.0.0.1:8765 ...
start "" "http://127.0.0.1:8765"
python -m academic_bot.cli serve --port 8765

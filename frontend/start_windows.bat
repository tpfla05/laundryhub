@echo off
chcp 65001 >nul
cd /d "%~dp0"
where node >nul 2>nul
if errorlevel 1 (
  echo Node.js 20 or higher is required.
  pause
  exit /b 1
)
echo LaundryHub Frontend: http://localhost:5173
node dev-server.mjs
pause

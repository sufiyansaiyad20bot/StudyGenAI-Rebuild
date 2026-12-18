@echo off
cd /d "%~dp0frontend"
if not exist "node_modules" ( echo Run setup.bat first. & pause & exit /b 1 )
echo Study Gen AI website: http://localhost:5173
call npm run dev
pause

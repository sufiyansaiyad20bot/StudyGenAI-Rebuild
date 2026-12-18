@echo off
cd /d "%~dp0"
start "Study Gen AI - backend" cmd /k "%~dp0run-backend.bat"
timeout /t 4 /nobreak >nul
start "Study Gen AI - website" cmd /k "%~dp0run-frontend.bat"
timeout /t 6 /nobreak >nul
start "" http://localhost:5173
echo Both services are starting in their own windows. Close those windows to stop the app.

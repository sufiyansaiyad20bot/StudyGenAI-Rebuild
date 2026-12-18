@echo off
cd /d "%~dp0backend"
if not exist "venv\Scripts\python.exe" ( echo Run setup.bat first. & pause & exit /b 1 )
venv\Scripts\python.exe -m pip install -q -r requirements-dev.txt
venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
pause

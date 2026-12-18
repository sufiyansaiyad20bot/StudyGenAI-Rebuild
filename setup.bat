@echo off
setlocal
cd /d "%~dp0"
echo ============================================
echo   Study Gen AI - first-time setup
echo ============================================

rem ---- find Python (3.10-3.12 recommended) ----
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY ( where python >nul 2>nul && set "PY=python" )
if not defined PY (
  echo [ERROR] Python was not found. Install Python 3.11 or 3.12 from https://www.python.org/downloads/
  echo         and tick "Add python.exe to PATH" in the installer. Then run setup.bat again.
  pause & exit /b 1
)
where node >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Node.js was not found. Install the LTS version from https://nodejs.org/ and run setup.bat again.
  pause & exit /b 1
)
%PY% --version
node --version

echo.
echo [1/5] Creating backend virtual environment...
if not exist "backend\venv\Scripts\python.exe" (
  %PY% -m venv backend\venv
  if errorlevel 1 ( echo [ERROR] Could not create the virtual environment. & pause & exit /b 1 )
)
echo [2/5] Installing backend packages (this can take a few minutes)...
call backend\venv\Scripts\python.exe -m pip install --upgrade pip
call backend\venv\Scripts\python.exe -m pip install -r backend\requirements.txt
if errorlevel 1 (
  echo [ERROR] Backend package install failed. If the error mentions faiss-cpu, use Python 3.11 or 3.12 and try again.
  pause & exit /b 1
)

echo [3/5] Downloading the local search model (about 130 MB, once)...
pushd backend
call venv\Scripts\python.exe warmup.py
if errorlevel 1 echo   (Could not download it now. The app still works with keyword search; run setup.bat again when online.)
popd

echo [4/5] Installing frontend packages...
pushd frontend
call npm install
if errorlevel 1 ( popd & echo [ERROR] npm install failed. Check your internet connection. & pause & exit /b 1 )
popd

echo [5/5] Creating configuration files...
if not exist "backend\.env" ( copy "backend\.env.example" "backend\.env" >nul & echo   created backend\.env )
if not exist "frontend\.env" ( copy "frontend\.env.example" "frontend\.env" >nul & echo   created frontend\.env )

echo.
echo ============================================
echo   Setup finished.
echo   NEXT STEP: open  backend\.env  in Notepad and paste your API key
echo   (LLM_API_KEY - for Groq or OpenRouter, switch the preset lines).
echo   Then double-click  run-all.bat
echo ============================================
pause

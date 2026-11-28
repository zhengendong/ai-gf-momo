@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

echo Starting MOMO AI Girlfriend (single-service mode)...
echo.

REM SERVER_PORT comes only from .env. Use 8001 when .env is absent.
set "SERVER_PORT=8001"
if exist ".env" (
  for /f "tokens=1,* delims==" %%A in ('findstr /R /C:"^SERVER_PORT=" ".env"') do set "SERVER_PORT=%%B"
)

REM Use a project-local Python environment. Global packages must not affect MOMO.
set "VENV_DIR=%~dp0.venv"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"
py -3.14 -c "import sys" >nul 2>&1
if errorlevel 1 (
  echo Python 3.14 was not found. Install Python 3.14 and try again.
  pause
  exit /b 1
)
if not exist "%VENV_PY%" (
  echo Creating project Python environment...
  py -3.14 -m venv "%VENV_DIR%"
  if errorlevel 1 (
    echo Failed to create the project Python environment.
    pause
    exit /b 1
  )
)

REM Verify versions and imports inside .venv, not in the global interpreter.
set "PY_DEPS_OK="
"%VENV_PY%" -c "from importlib.metadata import version; assert version('fastapi') == '0.115.6'; assert version('starlette') == '0.41.3'; assert version('uvicorn') == '0.34.0'; import fastapi, uvicorn, websockets, pydantic_settings, yaml, sqlalchemy, aiosqlite, httpx, dotenv, multipart, chromadb" >nul 2>&1
if not errorlevel 1 set "PY_DEPS_OK=1"
if not defined PY_DEPS_OK (
  echo Installing project Python dependencies...
  "%VENV_PY%" -m pip install --disable-pip-version-check -r "%~dp0requirements.txt"
  if errorlevel 1 (
    echo Failed to install project Python dependencies.
    pause
    exit /b 1
  )
  "%VENV_PY%" -c "from importlib.metadata import version; assert version('fastapi') == '0.115.6'; assert version('starlette') == '0.41.3'; assert version('uvicorn') == '0.34.0'; import fastapi, uvicorn, websockets, pydantic_settings, yaml, sqlalchemy, aiosqlite, httpx, dotenv, multipart, chromadb" >nul 2>&1
  if errorlevel 1 (
    echo Project Python dependency verification failed.
    pause
    exit /b 1
  )
)

cd frontend
if not exist "node_modules" (
  echo Installing frontend dependencies...
  call npm install --silent
  if errorlevel 1 (
    echo Failed to install frontend dependencies.
    pause
    exit /b 1
  )
)
REM Always rebuild so a launcher restart cannot serve an older frontend bundle.
echo Building frontend...
call npm run build
if errorlevel 1 (
  echo Frontend build failed.
  pause
  exit /b 1
)
cd ..

REM Stop an old backend and any orphan reload worker that inherited its socket.
REM A dead reload parent can still appear as the listener owner while spawn_main
REM keeps serving old code, so killing only the PID reported by netstat is unsafe.
for /f "tokens=5" %%A in ('netstat -ano ^| findstr ":%SERVER_PORT%.*LISTENING"') do (
  powershell -NoProfile -Command "$listenerId = [int]%%A; $processes = @(Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -eq $listenerId -or $_.ParentProcessId -eq $listenerId -or ($_.CommandLine -and $_.CommandLine.Contains(('parent_pid=' + $listenerId + ','))) }); $processes | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1
)

REM Never start a second backend while any previous listener still owns the port.
for /L %%I in (1,1,5) do (
  set "OLD_BACKEND_LISTENER="
  for /f "tokens=5" %%A in ('netstat -ano ^| findstr ":%SERVER_PORT%.*LISTENING"') do set "OLD_BACKEND_LISTENER=%%A"
  if defined OLD_BACKEND_LISTENER timeout /t 1 /nobreak >nul
)
if defined OLD_BACKEND_LISTENER (
  echo Failed to stop the previous backend on port %SERVER_PORT% ^(PID %OLD_BACKEND_LISTENER%^).
  echo Refusing to start another backend because the browser could reach stale code.
  pause
  exit /b 1
)

REM SERVER_RELOAD is deliberately off in the normal single-service launcher.
set "SERVER_RELOAD=false"
start "MOMO Backend" /min "%VENV_PY%" -m backend.main <nul

REM Wait for the backend and keep this window open when startup fails.
set "BACKEND_READY="
for /L %%I in (1,1,5) do (
  powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 1 http://127.0.0.1:%SERVER_PORT%/api/health | Out-Null; exit 0 } catch { exit 1 }"
  if not errorlevel 1 set "BACKEND_READY=1"
  if not defined BACKEND_READY timeout /t 1 /nobreak >nul
)

if not defined BACKEND_READY (
  echo Backend failed to start at http://127.0.0.1:%SERVER_PORT%
  echo Check .env SERVER_PORT and the backend process output.
  pause
  exit /b 1
)

REM The normal launcher must expose exactly one listener for the configured port.
set "BACKEND_LISTENER_COUNT=0"
for /f %%A in ('netstat -ano ^| findstr ":%SERVER_PORT%.*LISTENING" ^| find /C "LISTENING"') do set "BACKEND_LISTENER_COUNT=%%A"
if not "%BACKEND_LISTENER_COUNT%"=="1" (
  echo Expected one backend listener on port %SERVER_PORT%, found %BACKEND_LISTENER_COUNT%.
  echo Close the backend windows and run this launcher again.
  pause
  exit /b 1
)

REM Add a cache-busting query so an already-open browser tab loads the new bundle.
start http://127.0.0.1:%SERVER_PORT%/?v=%RANDOM%%RANDOM%

echo.
echo Started! http://127.0.0.1:%SERVER_PORT%
echo.

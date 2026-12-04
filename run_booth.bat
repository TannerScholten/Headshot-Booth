@echo off
setlocal enabledelayedexpansion
title Party Print Booth Server
cd /d "%~dp0"

set "VENV_DIR=%LOCALAPPDATA%\PartyPrintBooth\.venv"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"

echo =========================================================
echo    PARTY PRINT BOOTH - 1-CLICK LAUNCHER
echo =========================================================
echo.

if not exist "%VENV_PY%" (
    echo Local environment not found at "%VENV_DIR%".
    echo Running first-time setup...
    call "%~dp0setup_laptop.bat"
    if not exist "%VENV_PY%" (
        echo [ERROR] Virtual environment setup did not complete.
        pause
        exit /b 1
    )
)

if not exist "%~dp0config.json" (
    if exist "%~dp0config.example.json" (
        copy /Y "%~dp0config.example.json" "%~dp0config.json" >nul
        echo Created default config.json from config.example.json.
    )
)

echo Starting Party Print Booth at http://localhost:8000 ...
echo Keep this window open during the event. Press Ctrl+C to shut down cleanly.
echo.

REM Wait for /api/health before launching browser so HUD never loads a connection error
start /b "" powershell -NoProfile -WindowStyle Hidden -Command "for ($i = 0; $i -lt 40; $i++) { try { $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8000/api/health' -UseBasicParsing -TimeoutSec 1; if ($r.StatusCode -eq 200) { Start-Process 'http://localhost:8000'; break } } catch {} Start-Sleep -Milliseconds 500 }"

:server_loop
"%VENV_PY%" -m uvicorn src.app:app --host 127.0.0.1 --port 8000
set "EXIT_CODE=!errorlevel!"
if "!EXIT_CODE!"=="0" goto server_exit

echo.
echo [WARN] Booth server exited unexpectedly (code !EXIT_CODE!). Auto-restarting in 2 seconds...
timeout /t 2 /nobreak >nul
goto server_loop

:server_exit
echo.
echo Server stopped cleanly.
pause

@echo off
setlocal enabledelayedexpansion
title Party Print Booth - Laptop Setup
cd /d "%~dp0"

echo =========================================================
echo    PARTY PRINT BOOTH - LOCAL VENV SETUP
echo =========================================================
echo.

set "VENV_DIR=%LOCALAPPDATA%\PartyPrintBooth\.venv"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"

REM Locate Python 3
set "SYS_PY="
where py >nul 2>&1
if !errorlevel! equ 0 (
    py -3 --version >nul 2>&1
    if !errorlevel! equ 0 set "SYS_PY=py -3"
)
if not defined SYS_PY (
    where python >nul 2>&1
    if !errorlevel! equ 0 set "SYS_PY=python"
)

if not defined SYS_PY (
    echo [ERROR] Python 3.10+ not found on PATH.
    echo Install Python from https://www.python.org/downloads/ with "Add python.exe to PATH".
    pause
    exit /b 1
)

if not exist "%VENV_PY%" (
    echo Creating local virtual environment at:
    echo   %VENV_DIR%
    if not exist "%LOCALAPPDATA%\PartyPrintBooth" mkdir "%LOCALAPPDATA%\PartyPrintBooth"
    %SYS_PY% -m venv "%VENV_DIR%"
    if !errorlevel! neq 0 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
) else (
    echo Using existing local virtual environment:
    echo   %VENV_DIR%
)

echo.
echo Installing / updating dependencies from requirements.txt ...
"%VENV_PY%" -m pip install --upgrade pip
"%VENV_PY%" -m pip install -r "%~dp0requirements.txt"
if !errorlevel! neq 0 (
    echo [ERROR] Dependency installation failed.
    pause
    exit /b 1
)

if not exist "%~dp0config.json" (
    if exist "%~dp0config.example.json" (
        copy /Y "%~dp0config.example.json" "%~dp0config.json" >nul
        echo.
        echo Created config.json from config.example.json.
        echo IMPORTANT: Edit config.json to enter your Zenfolio password before the event!
    )
)

echo.
echo Checking Windows printers for Canon SELPHY CP1500 ...
if exist "%~dp0list_printers.py" (
    "%VENV_PY%" "%~dp0list_printers.py"
)

echo.
echo =========================================================
echo   SETUP COMPLETE!
echo   1. Edit config.json (Zenfolio credentials ^& dry_run=false)
echo   2. In Lightroom Classic: File ^> Plug-in Manager ^> Add:
echo      %~dp0PartyPrintBooth.lrplugin
echo   3. Double-click run_booth.bat to launch the Booth HUD.
echo =========================================================
echo.
pause

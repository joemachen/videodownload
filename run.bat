@echo off
setlocal
title Video Downloader
cd /d "%~dp0"

if not exist "logs"      mkdir logs
if not exist "downloads" mkdir downloads
if not exist "assets"    mkdir assets

:: ── First-time setup ──────────────────────────────────────────────────────
if exist "venv\Scripts\python.exe" goto :update

echo [VideoDownloader] Creating virtual environment...
python -m venv venv
if errorlevel 1 (
    echo [VideoDownloader] ERROR: Failed to create venv. Is Python 3.10+ installed and on PATH?
    pause
    exit /b 1
)

echo [VideoDownloader] Installing dependencies ^(first run, please wait^)...
venv\Scripts\pip install --quiet -r requirements.txt
if errorlevel 1 (
    echo [VideoDownloader] ERROR: pip install failed. Check your internet connection.
    pause
    exit /b 1
)
echo [VideoDownloader] Setup complete.
>"logs\last_update.txt" echo %date%
goto :launch

:: ── Silent update, at most once a day ─────────────────────────────────────
:: The update has to finish before the app starts (pip cannot replace files a
:: running app has loaded), so it delays the launch. Doing it on the first
:: launch of each day only keeps every other launch instant. Short network
:: timeouts keep an offline launch from hanging; a failed check is retried on
:: the next launch. Output goes to logs\update.log, never the screen.
:: To force a check, delete logs\last_update.txt.
:update
set "LAST_UPDATE="
if exist "logs\last_update.txt" set /p LAST_UPDATE=<"logs\last_update.txt"
if "%LAST_UPDATE%"=="%date%" goto :launch

echo %date% %time% - checking for updates >> logs\update.log
venv\Scripts\pip install --quiet --upgrade --disable-pip-version-check --timeout 5 --retries 1 -r requirements.txt >> logs\update.log 2>&1
if errorlevel 1 goto :launch
>"logs\last_update.txt" echo %date%

:launch
:: ── Launch app via pythonw (no console window) ────────────────────────────
:: "start /B" detaches the process so this batch file exits immediately,
:: closing any console window that was open.
start "" /B venv\Scripts\pythonw.exe -m src.main
endlocal

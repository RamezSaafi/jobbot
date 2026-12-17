@echo off
rem Daily jobbot run: fetch -> score -> prepare -> digest. Log goes to data\logs\run.log
cd /d "%~dp0"
if not exist data\logs mkdir data\logs
rem Started by the log-on trigger (argument 'logon'): skip if this job already ran in the last 5 hours.
if /i "%~1"=="logon" powershell -NoProfile -Command "if (Test-Path 'data\logs\run.log') { if (((Get-Date)-(Get-Item 'data\logs\run.log').LastWriteTime).TotalHours -lt 5) { exit 1 } }"
if /i "%~1"=="logon" if errorlevel 1 exit /b 0
set PYTHONIOENCODING=utf-8
set "PATH=%PATH%;%LOCALAPPDATA%\Programs\MiKTeX\miktex\bin\x64;%LOCALAPPDATA%\Programs\Ollama"
echo ===== %date% %time% ===== >> data\logs\run.log
python -u jobbot.py run >> data\logs\run.log 2>&1

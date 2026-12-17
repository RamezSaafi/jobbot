@echo off
rem Opens the jobbot dashboard in your browser (this computer only). Keep this window open while you use it.
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
python webapp.py
if errorlevel 1 pause

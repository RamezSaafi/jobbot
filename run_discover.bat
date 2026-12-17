@echo off
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
python -u discover.py >> data\logs\discover.log 2>&1
python -u discover_companies.py 1500 >> data\logs\discover.log 2>&1

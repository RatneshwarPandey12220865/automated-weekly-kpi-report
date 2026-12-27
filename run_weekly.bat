@echo off
rem Point Windows Task Scheduler at this file, for example every Monday at 08:00.
cd /d "%~dp0"
python kpi_pipeline.py >> pipeline.log 2>&1
exit /b %errorlevel%

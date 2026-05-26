@echo off
REM ============================================================
REM  NHL Playoff DB — Daily Update
REM  Called by Windows Task Scheduler every morning.
REM
REM  What this file does:
REM    1. Activates the project's Python virtual environment
REM    2. Runs daily_update.py
REM    3. Logs any errors to logs\task_scheduler.log
REM
REM  WHY a .bat file instead of calling Python directly?
REM    Task Scheduler needs a plain executable to call.
REM    The .bat activates the venv (so the right Python and
REM    libraries are used) before handing off to our script.
REM ============================================================

set PROJECT_DIR=C:\Users\Luc\LucsProjects\nhl-playoff-db
set PYTHON=%PROJECT_DIR%\venv\Scripts\python.exe
set SCRIPT=%PROJECT_DIR%\daily_update.py
set LOG=%PROJECT_DIR%\logs\task_scheduler.log

echo [%DATE% %TIME%] Starting daily update >> "%LOG%"

"%PYTHON%" "%SCRIPT%"

if %ERRORLEVEL% NEQ 0 (
    echo [%DATE% %TIME%] ERROR: daily_update.py exited with code %ERRORLEVEL% >> "%LOG%"
) else (
    echo [%DATE% %TIME%] Daily update completed successfully >> "%LOG%"
)

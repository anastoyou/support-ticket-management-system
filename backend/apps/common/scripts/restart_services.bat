@echo off
setlocal EnableExtensions

REM ==========================================
REM Restarts the app service and/or the database service on THIS machine.
REM No code pull, no build: only stop + start.
REM
REM   restart_services.bat launch server^|db^|all
REM       Starts a second copy of this script ("run") and returns at once.
REM       The second copy is not a child of the web server process, so it
REM       keeps running when the app service is stopped.
REM   restart_services.bat run server^|db^|all
REM       Does the restart. Output goes to the log file the caller set up.
REM
REM Reads from the environment (set by apps/common/server_control.py):
REM   APP_SERVICE  app service name      (default mtracker)
REM   DB_SERVICE   database service name (default postgresql-x64-18)
REM   PG_ISREADY   optional path to pg_isready.exe
REM   DB_PORT      database port         (default 5432)
REM Ends with "RESULT: SUCCESS" or "RESULT: FAILED"; the app reads that line.
REM ==========================================

if /i "%~1"=="launch" (
    start "server-restart" /b cmd.exe /d /c call "%~f0" run %2
    exit /b 0
)
if /i not "%~1"=="run" (
    echo Usage: %~nx0 launch^|run server^|db^|all
    exit /b 2
)

set "TARGET=%~2"
if not defined APP_SERVICE set "APP_SERVICE=mtracker"
if not defined DB_SERVICE set "DB_SERVICE=postgresql-x64-18"
if not defined DB_PORT set "DB_PORT=5432"
set "RESULT=SUCCESS"

if /i not "%TARGET%"=="server" if /i not "%TARGET%"=="db" if /i not "%TARGET%"=="all" (
    echo ERROR: Unknown target "%TARGET%". Use server, db or all.
    echo RESULT: FAILED
    exit /b 2
)

REM Let the web request that started this answer before anything stops.
REM "ping" is used for pauses: "timeout" fails when there is no console.
ping -n 4 127.0.0.1 >nul

echo [%DATE% %TIME%] Restart started. Target: %TARGET%

if /i "%TARGET%"=="server" goto DO_APP

REM ==========================================
REM Database
REM ==========================================
echo.
echo ==========================================
echo Restarting database service %DB_SERVICE%
echo ==========================================
call :RESTART_SERVICE "%DB_SERVICE%"
if errorlevel 1 (
    set "RESULT=FAILED"
) else (
    call :CHECK_DB
)
if /i "%TARGET%"=="db" goto FINISH

:DO_APP
REM ==========================================
REM App server
REM ==========================================
echo.
echo ==========================================
echo Restarting app service %APP_SERVICE%
echo ==========================================
call :RESTART_SERVICE "%APP_SERVICE%"
if errorlevel 1 set "RESULT=FAILED"

:FINISH
echo.
echo [%DATE% %TIME%] Restart finished.
echo RESULT: %RESULT%
if /i "%RESULT%"=="SUCCESS" exit /b 0
exit /b 1

REM ==========================================
REM Stops (if needed) and starts one service, waiting for each state.
REM Gives up after ~2 minutes per step.
REM ==========================================
:RESTART_SERVICE
set "SVC=%~1"
call :GET_SERVICE_STATE "%SVC%"
if /i "%SVC_STATE%"=="MISSING" (
    echo ERROR: Service %SVC% is not installed on this machine.
    exit /b 1
)
if /i "%SVC_STATE%"=="STOPPED" goto RS_START

echo Stopping %SVC%... current state: %SVC_STATE%
sc stop "%SVC%" >nul
set /a TRIES=0
:RS_WAIT_STOP
call :GET_SERVICE_STATE "%SVC%"
if /i "%SVC_STATE%"=="STOPPED" goto RS_STOPPED
set /a TRIES+=1
if %TRIES% GEQ 60 (
    echo ERROR: %SVC% did not stop within 2 minutes. State: %SVC_STATE%
    exit /b 1
)
ping -n 3 127.0.0.1 >nul
goto RS_WAIT_STOP
:RS_STOPPED
echo %SVC% stopped.

:RS_START
echo Starting %SVC%...
sc start "%SVC%" >nul
set /a TRIES=0
:RS_WAIT_START
call :GET_SERVICE_STATE "%SVC%"
if /i "%SVC_STATE%"=="RUNNING" (
    echo %SVC% is running.
    exit /b 0
)
set /a TRIES+=1
if /i "%SVC_STATE%"=="STOPPED" if %TRIES% GEQ 5 (
    echo ERROR: %SVC% stopped again right after starting. Check its own logs.
    exit /b 1
)
if %TRIES% GEQ 60 (
    echo ERROR: %SVC% did not start within 2 minutes. State: %SVC_STATE%
    exit /b 1
)
ping -n 3 127.0.0.1 >nul
goto RS_WAIT_START

REM ==========================================
REM Waits until PostgreSQL accepts connections, if pg_isready is available.
REM A failure here is reported but does not fail the restart.
REM ==========================================
:CHECK_DB
if not defined PG_ISREADY exit /b 0
if not exist "%PG_ISREADY%" (
    echo pg_isready not found at "%PG_ISREADY%"; skipping connection check.
    exit /b 0
)
set /a TRIES=0
:CD_LOOP
"%PG_ISREADY%" -h 127.0.0.1 -p %DB_PORT%
if not errorlevel 1 exit /b 0
set /a TRIES+=1
if %TRIES% GEQ 15 (
    echo WARNING: Database service is running but not accepting connections yet.
    exit /b 0
)
ping -n 3 127.0.0.1 >nul
goto CD_LOOP

REM ==========================================
REM Sets SVC_STATE to RUNNING, STOPPED, START_PENDING, ... or MISSING.
REM ==========================================
:GET_SERVICE_STATE
set "SVC_STATE=MISSING"
for /f "tokens=4" %%S in ('sc query "%~1" ^| findstr /i "STATE"') do set "SVC_STATE=%%S"
exit /b 0

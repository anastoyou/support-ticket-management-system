@echo off
setlocal

REM ==========================================
REM Project directory
REM ==========================================
cd /d C:\inetpub\wwwroot\support-ticket-management-system

if errorlevel 1 (
    echo ERROR: Failed to access project directory.
    exit /b 1
)

REM ==========================================
REM Pull latest code from Git
REM ==========================================
echo.
echo ==========================================
echo Pulling latest code from Git
echo ==========================================

git pull

if errorlevel 1 (
    echo ERROR: git pull failed.
    exit /b 1
)

REM ==========================================
REM Backend - Update Python packages
REM ==========================================
echo.
echo ==========================================
echo Updating Python packages
echo ==========================================

cd /d C:\inetpub\wwwroot\support-ticket-management-system\backend

if errorlevel 1 (
    echo ERROR: Failed to access backend directory.
    exit /b 1
)

venv\Scripts\python.exe -m pip install -r requirements.txt

if errorlevel 1 (
    echo ERROR: pip install failed.
    exit /b 1
)

REM ==========================================
REM Django - Make migrations
REM ==========================================
echo.
echo ==========================================
echo Creating Django migrations
echo ==========================================

venv\Scripts\python.exe manage.py makemigrations

if errorlevel 1 (
    echo ERROR: makemigrations failed.
    exit /b 1
)

REM ==========================================
REM Django - Apply migrations
REM ==========================================
echo.
echo ==========================================
echo Applying Django migrations
echo ==========================================

venv\Scripts\python.exe manage.py migrate

if errorlevel 1 (
    echo ERROR: migrate failed.
    exit /b 1
)

REM ==========================================
REM Generate permissions JSON
REM ==========================================
echo.
echo ==========================================
echo Generating default_permissions.json
echo ==========================================

venv\Scripts\python.exe manage.py permissions

if errorlevel 1 (
    echo ERROR: Permissions generation failed.
    exit /b 1
)

REM ==========================================
REM Build frontend
REM ==========================================
echo.
echo ==========================================
echo Installing frontend packages and building
echo ==========================================

cd /d C:\inetpub\wwwroot\support-ticket-management-system\frontend

if errorlevel 1 (
    echo ERROR: Failed to access frontend directory.
    exit /b 1
)

call npm install

if errorlevel 1 (
    echo ERROR: npm install failed.
    exit /b 1
)

call npm run build

if errorlevel 1 (
    echo ERROR: npm build failed.
    exit /b 1
)

REM ==========================================
REM Django - Collect static files
REM ==========================================
echo.
echo ==========================================
echo Collecting Django static files
echo ==========================================

cd /d C:\inetpub\wwwroot\support-ticket-management-system\backend

if errorlevel 1 (
    echo ERROR: Failed to access backend directory.
    exit /b 1
)

venv\Scripts\python.exe manage.py collectstatic --noinput

if errorlevel 1 (
    echo ERROR: Django collectstatic failed.
    exit /b 1
)

REM ==========================================
REM Stop mtracker service
REM ==========================================
echo.
echo ==========================================
echo Stopping mtracker service
echo ==========================================

sc stop mtracker

REM ==========================================
REM Wait until service stops
REM ==========================================
echo.
echo Waiting for mtracker service to stop...

REM The state is read once per check (reading it twice could miss a change in between).
REM "ping" is used for the 2 second pause: "timeout" fails when there is no console,
REM as when this script runs over SSH from refresh.bat. Gives up after 60 checks (~2 min).
set /a WAIT_TRIES=0

:WAIT_STOP
call :GET_SERVICE_STATE
if /i "%SVC_STATE%"=="STOPPED" goto SERVICE_STOPPED

if /i not "%SVC_STATE%"=="STOP_PENDING" goto STOP_FAILED
set /a WAIT_TRIES+=1
if %WAIT_TRIES% GEQ 60 goto STOP_TIMED_OUT
ping -n 3 127.0.0.1 >nul
goto WAIT_STOP

:STOP_FAILED
echo ERROR: mtracker service did not stop correctly. Current state: %SVC_STATE%
exit /b 1

:STOP_TIMED_OUT
echo ERROR: mtracker service is still stopping after 2 minutes.
exit /b 1

:SERVICE_STOPPED

echo mtracker service has stopped successfully.

REM ==========================================
REM Start mtracker service
REM ==========================================
echo.
echo ==========================================
echo Starting mtracker service
echo ==========================================

sc start mtracker

if errorlevel 1 (
    echo ERROR: Failed to start mtracker service.
    exit /b 1
)

REM ==========================================
REM Wait until service is running
REM ==========================================
echo.
echo Waiting for mtracker service to start...

set /a WAIT_TRIES=0

:WAIT_START
call :GET_SERVICE_STATE
if /i "%SVC_STATE%"=="RUNNING" goto SERVICE_RUNNING

if /i not "%SVC_STATE%"=="START_PENDING" goto START_FAILED
set /a WAIT_TRIES+=1
if %WAIT_TRIES% GEQ 60 goto START_TIMED_OUT
ping -n 3 127.0.0.1 >nul
goto WAIT_START

:START_FAILED
echo ERROR: mtracker service did not start correctly. Current state: %SVC_STATE%
exit /b 1

:START_TIMED_OUT
echo ERROR: mtracker service is still starting after 2 minutes.
exit /b 1

:SERVICE_RUNNING

echo.
echo ==========================================
echo mtracker service is running.
echo Deployment completed successfully!
echo ==========================================

pause
endlocal
exit /b 0

REM ==========================================
REM Sets SVC_STATE to the mtracker state (RUNNING, STOPPED, START_PENDING, ...)
REM ==========================================
:GET_SERVICE_STATE
set "SVC_STATE=UNKNOWN"
for /f "tokens=4" %%S in ('sc query mtracker ^| findstr /i "STATE"') do set "SVC_STATE=%%S"
exit /b 0

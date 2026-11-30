@echo off
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
pushd "%~dp0"
set "CHECK_DESKTOP=%~dp0dist\SafeFlow\SafeFlow.exe"
if exist "%CHECK_DESKTOP%" if "%~1"=="" goto desktop
if exist "%CHECK_DESKTOP%" if "%~1"=="--full" goto desktop_full
if "%~1"=="" if not exist "%~dp0runtime\python.exe" (
    echo SafeFlow.exe was not found. Extract the R6.2 Windows ZIP into dist.
    pause
    popd
    exit /b 1
)
set "CHECK_PYTHON=%~dp0runtime\python.exe"
if exist "%CHECK_PYTHON%" goto run
set "CHECK_PYTHON=%~dp0.venv\Scripts\python.exe"
if exist "%CHECK_PYTHON%" goto run
set "CHECK_PYTHON=python"
:run
"%CHECK_PYTHON%" "%~dp0scripts\verify_package.py" %*
set "CHECK_EXIT=%ERRORLEVEL%"
goto finish
:desktop
start "" /wait "%CHECK_DESKTOP%" --continuous-smoke "%~dp0experiments\output\desktop-self-check"
set "CHECK_EXIT=%ERRORLEVEL%"
goto desktop_result
:desktop_full
start "" /wait "%CHECK_DESKTOP%" --check-matrix "%~dp0experiments\output\desktop-self-check"
set "CHECK_EXIT=%ERRORLEVEL%"
:desktop_result
if "%CHECK_EXIT%"=="0" echo Desktop check passed. See experiments\output\desktop-self-check.
if not "%CHECK_EXIT%"=="0" echo Desktop check failed. See experiments\output\desktop-self-check.
:finish
echo.
echo Press any key to close this window.
pause
popd
exit /b %CHECK_EXIT%

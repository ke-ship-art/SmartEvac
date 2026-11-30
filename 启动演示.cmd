@echo off
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
if "%~1"=="" if exist "%~dp0dist\SafeFlow\SafeFlow.exe" (
    start "" /D "%~dp0dist\SafeFlow" "%~dp0dist\SafeFlow\SafeFlow.exe"
    exit /b
)
if "%~1"=="" if not exist "%~dp0runtime\python.exe" (
    echo SafeFlow.exe was not found. Extract the R6.2 Windows ZIP into dist.
    pause
    exit /b 1
)
pushd "%~dp0"
set "DEMO_PYTHON=%~dp0runtime\python.exe"
if exist "%DEMO_PYTHON%" goto run
set "DEMO_PYTHON=%~dp0.venv\Scripts\python.exe"
if exist "%DEMO_PYTHON%" goto run
set "DEMO_PYTHON=python"
where python >nul 2>nul
if not errorlevel 1 goto run
echo Python was not found. Please follow the setup steps in README.md.
pause
popd
exit /b 1
:run
set "DEMO_SCRIPT=demo_viewer.py"
if "%~1"=="--console" set "DEMO_SCRIPT=demo.py"
if "%~1"=="--smoke-test" set "DEMO_SCRIPT=demo.py"
if "%~1"=="--model" set "DEMO_SCRIPT=demo.py"
"%DEMO_PYTHON%" "%~dp0scripts\%DEMO_SCRIPT%" %*
set "DEMO_EXIT_CODE=%ERRORLEVEL%"
if "%DEMO_EXIT_CODE%"=="0" goto finish
if "%DEMO_EXIT_CODE%"=="130" goto finish
echo.
echo The demo could not start. See the error above and the setup steps in README.md.
:finish
if "%DEMO_SCRIPT%"=="demo_viewer.py" if "%DEMO_EXIT_CODE%"=="0" goto done
for %%A in (%*) do if "%%~A"=="--smoke-test" goto done
echo.
echo Press any key to close this window.
pause
:done
popd
exit /b %DEMO_EXIT_CODE%

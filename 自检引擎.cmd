@echo off
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
pushd "%~dp0"
set "CHECK_PYTHON=%~dp0runtime\python.exe"
if exist "%CHECK_PYTHON%" goto run
set "CHECK_PYTHON=%~dp0.venv\Scripts\python.exe"
if exist "%CHECK_PYTHON%" goto run
set "CHECK_PYTHON=python"
:run
"%CHECK_PYTHON%" "%~dp0scripts\verify_package.py" %*
set "CHECK_EXIT=%ERRORLEVEL%"
echo.
echo Press any key to close this window.
pause
popd
exit /b %CHECK_EXIT%

@echo off
setlocal DisableDelayedExpansion
"%~dp0app\runtime\python.exe" -B "%~dp0app\host_manager.py" %*
set "result=%errorlevel%"
if "%~1"=="" if not "%result%"=="0" pause
exit /b %result%

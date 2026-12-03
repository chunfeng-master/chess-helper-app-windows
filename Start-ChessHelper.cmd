@echo off
setlocal
pushd "%~dp0" || exit /b 1
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File ".\scripts\start_windows.ps1"
set "code=%ERRORLEVEL%"
if not "%code%"=="0" pause
popd
exit /b %code%

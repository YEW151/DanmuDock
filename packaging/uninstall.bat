@echo off
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall.ps1" %*
set CODE=%ERRORLEVEL%
echo.
if not "%CODE%"=="0" (echo Uninstall failed, exit code %CODE%) else (echo Uninstall finished.)
pause
exit /b %CODE%

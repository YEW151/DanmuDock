@echo off
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set CODE=%ERRORLEVEL%
echo.
if not "%CODE%"=="0" (echo Install failed, exit code %CODE%) else (echo Install finished.)
pause
exit /b %CODE%

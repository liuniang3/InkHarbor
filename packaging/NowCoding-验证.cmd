@echo off
setlocal
if not exist "%~dp0PingDesk.exe" (
  echo Please extract PingDesk.exe and this launcher to the same folder first.
  pause
  exit /b 1
)
start "" "%~dp0PingDesk.exe" --verify-nowcoding
exit /b %errorlevel%

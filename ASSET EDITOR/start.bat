@echo off
setlocal
cd /d "%~dp0.."
python "ASSET EDITOR\server.py"
if errorlevel 1 (
  echo.
  echo Wot Asset Editor stopped with an error.
  pause
)
endlocal

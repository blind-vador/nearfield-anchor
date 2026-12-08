@echo off
rem Assistant d'installation d'une machine compagne nearfield (Windows) : double-clic.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0installer-compagne.ps1" %*
echo.
pause

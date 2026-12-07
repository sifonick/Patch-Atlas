@echo off
setlocal
title Patch Atlas Map Exporter
echo Patch Atlas Map Exporter - roads, footpaths, buildings, trees and terrain from any DayZ map
echo.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Export-Map.ps1" %*
set "result=%errorlevel%"
pause
exit /b %result%

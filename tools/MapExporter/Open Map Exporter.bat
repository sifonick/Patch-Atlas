@echo off
rem Opens the Patch Atlas Map Exporter window (gui\map_exporter_gui.py).
rem It runs Export-Map.ps1 for you, so the command line is no longer needed.
setlocal
set "GUI=%~dp0gui\map_exporter_gui.py"
where pyw >nul 2>nul && (start "" pyw -3 "%GUI%" & exit /b 0)
where pythonw >nul 2>nul && (start "" pythonw "%GUI%" & exit /b 0)
title Patch Atlas Map Exporter
echo The Map Exporter window needs Python 3 (it also builds the map pack).
echo.
echo Opening the Python download page. Install it with the default options,
echo tick "Add python.exe to PATH", then double-click this file again.
start "" https://www.python.org/downloads/windows/
pause

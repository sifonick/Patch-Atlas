@echo off
setlocal
set "HERE=%~dp0"
cd /d "%HERE%..\..\.." || exit /b 1
echo Stop other Patch Atlas captures first and leave the DayZ window visible.
echo T: Try six mixed jobs on one PC without uploading.
echo R: Capture this PC's share and upload completed batches.
echo A: Capture everything on this PC. Do not run this option on both PCs.
choice /C TRA /N /M "Pick T, R or A: "
if errorlevel 3 goto all
if errorlevel 2 goto run
if not errorlevel 1 goto end
if exist "%HERE%STOP.txt" goto stopped
python tools\object-search\studio\run_batch.py 6 --missing-set studio --bags-gloves --one-pc
set "RC=%ERRORLEVEL%"
echo Trial exit code: %RC%. No upload. Review the saved photos first.
goto end
:all
set "SHARE=--one-pc"
:run
if exist "%HERE%STOP.txt" goto stopped
python tools\object-search\studio\run_batch.py 30 --missing-set studio --bags-gloves %SHARE% --push
set "RC=%ERRORLEVEL%"
if exist "%HERE%STOP.txt" goto stopped
if "%RC%"=="0" goto run
if "%RC%"=="10" goto done
echo Run stopped with code %RC%. Any photos saved locally were kept.
goto end
:done
echo No eligible bags or gloves remain on this PC's queue.
goto end
:stopped
del "%HERE%STOP.txt"
echo Stopped without starting another batch.
:end
pause

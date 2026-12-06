@echo off
setlocal
set "HERE=%~dp0"
cd /d "%HERE%..\..\.."
echo Stop other Patch Atlas capture batches on this PC first.
echo T: Try a small mixed batch on one PC, without uploading.
echo R: Capture this PC's share and upload each completed batch.
choice /C TR /N /M "Pick T for trial or R for a full run: "
if errorlevel 2 goto run
if not errorlevel 1 goto end
if exist "%HERE%STOP.txt" goto stopped
python tools\object-search\studio\run_batch.py 8 --missing-set studio --vehicles-props --one-pc
set "RC=%ERRORLEVEL%"
echo Trial exit code: %RC%. No upload. Review images before starting a full run.
goto end
:run
if exist "%HERE%STOP.txt" goto stopped
python tools\object-search\studio\run_batch.py 200 --missing-set studio --vehicles-props --push
set "RC=%ERRORLEVEL%"
if exist "%HERE%STOP.txt" goto stopped
if "%RC%"=="0" goto run
if "%RC%"=="10" goto done
echo Run stopped with code %RC%. Any photos saved locally were kept.
goto end
:done
echo No eligible vehicles or props remain on this PC's queue.
goto end
:stopped
del "%HERE%STOP.txt"
echo Stopped without starting another batch.
:end
pause

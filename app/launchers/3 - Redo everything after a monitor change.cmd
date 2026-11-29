@echo off
rem Use after adding/removing/rotating/moving monitors (set the new arrangement in Windows Display settings first).
rem Preserves per-monitor diagonals from layout.json (or use Launcher 5 -> Monitors & Calibration tab for mixed sizes).
echo This re-reads your monitor layout and re-renders all videos from Originals (takes a few minutes).
echo Tip: If you changed to a different monitor size (e.g. 32 inch), use Launcher 5 -> Monitors tab first!
pause
set "ENGINE=%~dp0..\engine"
for /f "usebackq delims=" %%D in (`python -c "import json; lay=json.load(open(r'%ENGINE%\layout.json')); print(' '.join(f'{m[\"name\"]}={m[\"diagonal\"]}' for m in lay.get('monitors',[])))" 2^>nul`) do set "DIAGS=%%D"
if "%DIAGS%"=="" set "DIAGS=27"
python "%ENGINE%\spanvideo.py" detect --diagonal %DIAGS%
if errorlevel 1 goto failed
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%ENGINE%\render_all.ps1" -Redo
echo.
pause
exit /b
:failed
echo Could not read the monitor layout.
pause

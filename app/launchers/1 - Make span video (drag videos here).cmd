@echo off
rem Drag one or more videos onto this file. Each becomes an aligned span video in CustomSpan.
setlocal
set "ENGINE=%~dp0..\engine"
for /f "usebackq delims=" %%D in (`python -c "import sys; sys.path.insert(0, r'%ENGINE%'); import spanvideo as sv; print(sv.load_config()['custom_span_dir'])"`) do set "DEST=%%D"
if "%~1"=="" goto usage
:next
if "%~1"=="" goto finished
echo.
echo === %~nx1
python "%ENGINE%\spanvideo.py" render "%~1" --out "%ENGINE%\Ready\%~n1_span.mp4"
if errorlevel 1 goto failed
set "NAME=%~n1_span.mp4"
powershell.exe -NoProfile -Command "New-Item -ItemType Directory -Force -Path $env:DEST | Out-Null; Move-Item -LiteralPath (Join-Path $env:ENGINE ('Ready\' + $env:NAME)) -Destination $env:DEST -Force"
echo Added to CustomSpan.
shift
goto next
:failed
echo FAILED: %~nx1
shift
goto next
:usage
echo Drag one or more videos onto this file (for example from the Originals folder).
:finished
echo.
pause

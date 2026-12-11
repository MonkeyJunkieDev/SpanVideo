@echo off
setlocal
where python >nul 2>&1
if errorlevel 1 (
    echo Python 3 is not installed yet.
    echo Double-click "Setup SpanWallpaper.cmd" in this folder to install SpanWallpaper Studio and prerequisites automatically.
    echo.
    pause
    exit /b 1
)
set "SCRIPT=%~dp0app\engine\framing_picker.py"
where pythonw >nul 2>&1
if not errorlevel 1 (
    start "" pythonw "%SCRIPT%"
    exit /b 0
)
python "%SCRIPT%"
if errorlevel 1 pause

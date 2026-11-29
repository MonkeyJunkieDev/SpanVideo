@echo off
rem Opens SpanVideo Studio desktop app (Framing, AI Backdrops, Monitors & Calibration, How to Use).
set "SCRIPT=%~dp0..\engine\framing_picker.py"
where pythonw >nul 2>&1
if not errorlevel 1 (
    start "" pythonw "%SCRIPT%"
    exit /b 0
)
python "%SCRIPT%"
if errorlevel 1 pause

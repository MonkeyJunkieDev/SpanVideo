@echo off
rem Makes a span version of every video in Originals that doesn't have one in CustomSpan yet.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0..\engine\render_all.ps1"
echo.
pause

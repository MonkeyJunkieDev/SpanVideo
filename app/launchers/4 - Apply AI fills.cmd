@echo off
rem Re-renders every wallpaper whose framing.json fill is "ai" (using AI-fill\<name>_filled.png).
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0..\engine\ai_apply.ps1"
echo.
pause

@echo off
setlocal EnableExtensions
title OBS Remote Hotkeys - Uninstall

set "INSTALL_DIR=%LOCALAPPDATA%\OBSRemoteHotkeys"

REM Run from a temp copy so the install folder isn't locked by this script.
if /i not "%~1"=="--run" (
    copy /y "%~f0" "%TEMP%\obsrh_uninstall.bat" >nul
    start "" "%TEMP%\obsrh_uninstall.bat" --run
    exit /b 0
)

echo.
echo This removes OBS Remote Hotkeys from this PC.
echo.
choice /c YN /m "Continue"
if errorlevel 2 goto cancelled

taskkill /im obs_remote_hotkeys.exe /f >nul 2>&1

powershell -NoProfile -ExecutionPolicy Bypass -Command "foreach ($p in @([Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Desktop'))) { Remove-Item -LiteralPath (Join-Path $p 'OBS Remote Hotkeys.lnk') -ErrorAction SilentlyContinue }"
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\OBSRemoteHotkeys" /f >nul 2>&1

echo.
echo config.ini holds your IP, password and keybinds.
choice /c YN /m "Keep it (Y) or delete everything (N)"
if errorlevel 2 goto delete_all

for %%F in ("%INSTALL_DIR%\*") do if /i not "%%~nxF"=="config.ini" del /f /q "%%F" >nul 2>&1
echo Removed the app. Your settings were kept in %INSTALL_DIR%\config.ini
goto finished

:delete_all
rmdir /s /q "%INSTALL_DIR%" >nul 2>&1
echo Removed everything.

:finished
echo.
pause
exit /b 0

:cancelled
echo Cancelled. Nothing was removed.
pause
exit /b 0

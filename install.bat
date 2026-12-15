@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title OBS Remote Hotkeys - Installer

REM ---------------------------------------------------------------------
REM One-click installer. It will:
REM   1. find Python (and install it for you with winget if it is missing)
REM   2. build obs_remote_hotkeys.exe in a temporary folder
REM   3. install it to %LOCALAPPDATA%\OBSRemoteHotkeys (no admin needed)
REM   4. add Start Menu + Desktop shortcuts and an "Apps" uninstall entry
REM Re-running it updates the app and keeps your existing config.ini.
REM ---------------------------------------------------------------------

set "EXE_NAME=obs_remote_hotkeys.exe"
set "INSTALL_DIR=%LOCALAPPDATA%\OBSRemoteHotkeys"
set "BUILD_DIR=%TEMP%\obsrh_build"

echo.
echo  ==============================
echo    OBS Remote Hotkeys installer
echo  ==============================
echo.

if not exist "%~dp0obs_remote_hotkeys_gui.py" goto bad_folder
if not exist "%~dp0requirements.txt" goto bad_folder

REM ---- 1. find Python ----------------------------------------------------
echo [1/4] Looking for Python...
set "PY="
py -3 --version >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if not defined PY (
    python --version >nul 2>&1
    if not errorlevel 1 set "PY=python"
)
if not defined PY (
    for %%P in (
        "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
        "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
        "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
    ) do if exist %%P if not defined PY set "PY=%%~P"
)
if defined PY goto have_python

echo       Python not found. Installing Python 3.12 for your user with winget
echo       (one time, about a minute)...
where winget >nul 2>&1
if errorlevel 1 goto no_winget
winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PY goto no_python

:have_python
echo       Using: %PY%

REM ---- 2. build ----------------------------------------------------------
echo.
echo [2/4] Building the app (needs internet for a minute)...
taskkill /im %EXE_NAME% /f >nul 2>&1
if exist "%BUILD_DIR%" rmdir /s /q "%BUILD_DIR%"
mkdir "%BUILD_DIR%"

"%PY%" -m venv "%BUILD_DIR%\venv" 2>nul
if errorlevel 1 %PY% -m venv "%BUILD_DIR%\venv"
if not exist "%BUILD_DIR%\venv\Scripts\python.exe" goto fail

"%BUILD_DIR%\venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r "%~dp0requirements.txt"
if errorlevel 1 goto fail

"%BUILD_DIR%\venv\Scripts\python.exe" -m PyInstaller --noconfirm --onefile --windowed --name obs_remote_hotkeys --distpath "%BUILD_DIR%\dist" --workpath "%BUILD_DIR%\work" --specpath "%BUILD_DIR%" "%~dp0obs_remote_hotkeys_gui.py"
if errorlevel 1 goto fail
if not exist "%BUILD_DIR%\dist\%EXE_NAME%" goto fail

REM ---- 3. install --------------------------------------------------------
echo.
echo [3/4] Installing to %INSTALL_DIR% ...
if not exist "%INSTALL_DIR%" mkdir "%INSTALL_DIR%"
copy /y "%BUILD_DIR%\dist\%EXE_NAME%" "%INSTALL_DIR%\%EXE_NAME%" >nul
if errorlevel 1 goto fail
copy /y "%~dp0uninstall.bat" "%INSTALL_DIR%\uninstall.bat" >nul
if exist "%INSTALL_DIR%\config.ini" (
    echo       Keeping your existing config.ini
) else (
    copy "%~dp0config.ini" "%INSTALL_DIR%\config.ini" >nul
)

REM ---- 4. shortcuts + uninstall entry -----------------------------------
echo.
echo [4/4] Creating shortcuts...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s = New-Object -ComObject WScript.Shell; foreach ($p in @([Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Desktop'))) { $l = $s.CreateShortcut((Join-Path $p 'OBS Remote Hotkeys.lnk')); $l.TargetPath = '%INSTALL_DIR%\%EXE_NAME%'; $l.WorkingDirectory = '%INSTALL_DIR%'; $l.Save() }"

set "UKEY=HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\OBSRemoteHotkeys"
reg add "%UKEY%" /v DisplayName /d "OBS Remote Hotkeys" /f >nul
reg add "%UKEY%" /v DisplayIcon /d "%INSTALL_DIR%\%EXE_NAME%" /f >nul
reg add "%UKEY%" /v InstallLocation /d "%INSTALL_DIR%" /f >nul
reg add "%UKEY%" /v UninstallString /d "\"%INSTALL_DIR%\uninstall.bat\"" /f >nul
reg add "%UKEY%" /v NoModify /t REG_DWORD /d 1 /f >nul

rmdir /s /q "%BUILD_DIR%" >nul 2>&1

echo.
echo  ==============================
echo    Installed!
echo  ==============================
echo  App:      %INSTALL_DIR%\%EXE_NAME%
echo  Settings: %INSTALL_DIR%\config.ini
echo  Open it from the Desktop or Start Menu shortcut "OBS Remote Hotkeys".
echo  To remove it later: Windows Settings, Apps, OBS Remote Hotkeys
echo  (or run uninstall.bat from the install folder).
echo.
choice /c YN /m "Launch it now"
if errorlevel 2 goto done
start "" "%INSTALL_DIR%\%EXE_NAME%"
goto done

:bad_folder
echo ERROR: Can't find the app files next to install.bat.
echo Extract the whole zip first (right-click, Extract All), then run
echo install.bat from inside the extracted folder.
goto end_error

:no_winget
echo.
echo ERROR: Python is missing and winget isn't available to install it.
echo Install Python 3.12 from https://www.python.org/downloads/ (tick
echo "Add python.exe to PATH"), then run install.bat again.
goto end_error

:no_python
echo.
echo ERROR: The Python install didn't finish. Install Python 3.12 from
echo https://www.python.org/downloads/ and run install.bat again.
goto end_error

:fail
echo.
echo ERROR: The build failed - scroll up for the first error message.
echo Common causes: no internet connection, or antivirus blocking pip/PyInstaller.

:end_error
rmdir /s /q "%BUILD_DIR%" >nul 2>&1
echo.
pause
exit /b 1

:done
endlocal
exit /b 0

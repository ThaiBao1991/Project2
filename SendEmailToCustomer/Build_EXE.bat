@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title Build MonthlyDataApp EXE (--onedir)

set "NO_PAUSE=0"
if /I "%~1"=="--nopause" set "NO_PAUSE=1"

set "PYTHON_CMD="
python --version >nul 2>&1 && set "PYTHON_CMD=python"
if not defined PYTHON_CMD py -3 --version >nul 2>&1 && set "PYTHON_CMD=py -3"
if not defined PYTHON_CMD py --version >nul 2>&1 && set "PYTHON_CMD=py"

if not defined PYTHON_CMD goto :NO_PYTHON

echo [*] Dang kiem tra PyInstaller...
%PYTHON_CMD% -m PyInstaller --version >nul 2>&1
if not "%ERRORLEVEL%"=="0" goto :INSTALL_PYINSTALLER
goto :START_BUILD

:INSTALL_PYINSTALLER
echo [*] May chua co PyInstaller. Dang tu dong cai dat...
%PYTHON_CMD% -m pip install "pyinstaller>=6.0.0"
if not "%ERRORLEVEL%"=="0" %PYTHON_CMD% -m pip install --user "pyinstaller>=6.0.0"
%PYTHON_CMD% -m PyInstaller --version >nul 2>&1
if not "%ERRORLEVEL%"=="0" goto :PYINSTALLER_FAIL

:START_BUILD
echo [*] Dang kiem tra thu vien runtime can thiet...
%PYTHON_CMD% -B -c "import main; main.check_and_install_packages()"
if not "%ERRORLEVEL%"=="0" goto :BUILD_FAIL

echo [*] Dang don sach thu muc build cu...
if exist "%~dp0build" rmdir /s /q "%~dp0build"
if exist "%~dp0dist\MonthlyDataApp" rmdir /s /q "%~dp0dist\MonthlyDataApp"

echo [*] Dang dong goi MonthlyDataApp.exe (--onedir, noconsole) tu main.spec...
%PYTHON_CMD% -B -m PyInstaller --noconfirm --clean "%~dp0main.spec"
set "BUILD_EXIT=%ERRORLEVEL%"
if not "%BUILD_EXIT%"=="0" goto :BUILD_FAIL

if not exist "%~dp0dist\MonthlyDataApp\MonthlyDataApp.exe" goto :BUILD_FAIL

echo [OK] Dong goi thanh cong: "%~dp0dist\MonthlyDataApp\MonthlyDataApp.exe"
if "%NO_PAUSE%"=="0" pause
exit /b 0

:NO_PYTHON
echo [LOI] Khong tim thay Python 3 tren may tinh nay!
if "%NO_PAUSE%"=="0" pause
exit /b 1

:PYINSTALLER_FAIL
echo [LOI] Khong the cai dat PyInstaller tu dong. Vui long chay: python -m pip install pyinstaller
if "%NO_PAUSE%"=="0" pause
exit /b 1

:BUILD_FAIL
echo [LOI] Qua trinh dong goi EXE that bai (ma loi: %BUILD_EXIT%).
if "%NO_PAUSE%"=="0" pause
exit /b 1

@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion

if not exist ".git" (
    echo [LOI] Khong tim thay thu muc .git tai thu muc hien tai.
    echo Hay dat file .bat nay cung cap voi thu muc .git roi chay lai.
    pause
    exit /b 1
)

for /f "delims=" %%b in ('git rev-parse --abbrev-ref HEAD 2^>nul') do set "CURR_BRANCH=%%b"
if "!CURR_BRANCH!"=="" set "CURR_BRANCH=main"

for /f %%s in ('powershell -NoProfile -Command "$s=(Get-ChildItem -LiteralPath '.git' -Recurse -Force -ErrorAction SilentlyContinue | Measure-Object -Property Length -Sum).Sum; [math]::Round($s/1MB, 2)"') do set "SIZE_BEFORE=%%s"

echo ========================================================
echo   DON LICHSU GIT - CHI GIU 1 COMMIT HIEN TAI
echo ========================================================
echo Thu muc : %cd%
echo Nhanh   : !CURR_BRANCH!
echo .git truoc khi don: !SIZE_BEFORE! MB
echo.
echo [CANH BAO] Toan bo lich su commit cu se bi xoa!
echo Mot ban sao luu .git se duoc tao tu dong truoc khi chay.
set /p "CONFIRM=Ban co chac chan muon tiep tuc? (Y/N): "
if /i not "!CONFIRM!"=="Y" (
    echo Da huy thao tac.
    pause
    exit /b 0
)

set "PARENT_DIR=%cd%\.."
for %%I in ("%PARENT_DIR%") do set "PARENT_DIR=%%~fI"
for %%N in ("%cd%") do set "REPO_NAME=%%~nxN"
set "BACKUP_GIT=!PARENT_DIR!\!REPO_NAME!_git_backup_%date:~-4%%date:~3,2%%date:~0,2%_%time:~0,2%%time:~3,2%%time:~6,2%"
set "BACKUP_GIT=!BACKUP_GIT: =0!"

echo.
echo [1/5] Dang sao luu .git sang: "!BACKUP_GIT!"
xcopy ".git" "!BACKUP_GIT!\" /E /I /H /Q >nul
if errorlevel 1 (
    echo [LOI] Khong sao luu duoc .git. Dung thao tac de an toan.
    pause
    exit /b 1
)

echo [2/5] Dang tao nhanh tam khong lich su...
git checkout --orphan _squash_temp_branch_
if errorlevel 1 (
    echo [LOI] Khong tao duoc orphan branch.
    pause
    exit /b 1
)

echo [3/5] Dang add toan bo file va tao 1 commit duy nhat...
git add -A
git commit -m "Squashed initial commit"
if errorlevel 1 (
    echo [LOI] Loi khi commit. Dang quay lai nhanh "!CURR_BRANCH!"...
    git checkout -f "!CURR_BRANCH!"
    git branch -D _squash_temp_branch_ >nul 2>&1
    pause
    exit /b 1
)

echo [4/5] Dang xoa nhanh cu va doi ten thanh "!CURR_BRANCH!"...
git branch -D "!CURR_BRANCH!" >nul 2>&1
git branch -m "!CURR_BRANCH!"

echo [5/5] Dang don dep object rac (git gc)...
git reflog expire --expire=now --all
git gc --prune=now --aggressive

for /f %%s in ('powershell -NoProfile -Command "$s=(Get-ChildItem -LiteralPath '.git' -Recurse -Force -ErrorAction SilentlyContinue | Measure-Object -Property Length -Sum).Sum; [math]::Round($s/1MB, 2)"') do set "SIZE_AFTER=%%s"

echo.
echo ========================================================
echo   HOAN TAT!
echo   .git truoc : !SIZE_BEFORE! MB
echo   .git sau   : !SIZE_AFTER! MB
echo   Backup     : !BACKUP_GIT!
echo ========================================================
echo Neu da push len remote, hay chay thu cong:
echo   git push -f origin !CURR_BRANCH!
echo.
pause
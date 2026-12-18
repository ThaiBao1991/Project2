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
echo [CANH BAO] Toan bo lich su commit cu se bi XOA VINH VIEN (khong backup)!
set /p "CONFIRM=Ban co chac chan muon tiep tuc? (Y/N): "
if /i not "!CONFIRM!"=="Y" (
    echo Da huy thao tac.
    pause
    exit /b 0
)

echo.
echo [1/4] Dang tao nhanh tam khong lich su...
git checkout --orphan _squash_temp_branch_
if errorlevel 1 (
    echo [LOI] Khong tao duoc orphan branch.
    pause
    exit /b 1
)

echo [2/4] Dang add toan bo file va tao 1 commit duy nhat...
git add -A
git commit -m "Squashed initial commit"
if errorlevel 1 (
    echo [LOI] Loi khi commit. Dang quay lai nhanh "!CURR_BRANCH!"...
    git checkout -f "!CURR_BRANCH!"
    git branch -D _squash_temp_branch_ >nul 2>&1
    pause
    exit /b 1
)

echo [3/4] Dang xoa nhanh cu va doi ten thanh "!CURR_BRANCH!"...
git branch -D "!CURR_BRANCH!" >nul 2>&1
git branch -m "!CURR_BRANCH!"

echo [4/4] Dang don dep object rac (git gc)...
git reflog expire --expire=now --all
git gc --prune=now --aggressive

for /f %%s in ('powershell -NoProfile -Command "$s=(Get-ChildItem -LiteralPath '.git' -Recurse -Force -ErrorAction SilentlyContinue | Measure-Object -Property Length -Sum).Sum; [math]::Round($s/1MB, 2)"') do set "SIZE_AFTER=%%s"

echo.
echo ========================================================
echo   HOAN TAT!
echo   .git truoc : !SIZE_BEFORE! MB
echo   .git sau   : !SIZE_AFTER! MB
echo ========================================================
echo Neu da push len remote, hay chay thu cong:
echo   git push -f origin !CURR_BRANCH!
echo.
pause
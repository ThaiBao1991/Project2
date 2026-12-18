@echo off
setlocal DisableDelayedExpansion

:: ============================================================================
:: optimize_git.bat - Universal Git Size Optimizer (Fast, Safe, Zero-PowerShell)
:: Usage:
::   1. Double-click inside any Git project folder
::   2. Drag and drop any Git project folder onto this .bat
::   3. CLI: optimize_git.bat [repo_path] [--mode 1|2|3|4|5] [--backup|--no-backup] [--prune-tags] [--push] [--yes] [--no-pause]
:: ============================================================================

set "ARG_PATH="
set "ARG_MODE="
set "ARG_BACKUP="
set "ARG_PRUNE_TAGS=0"
set "ARG_PUSH=0"
set "ARG_YES=0"
set "ARG_NO_PAUSE=0"

:parse_args
if "%~1"=="" goto :args_done
set "CURR_ARG=%~1"
if /i "%CURR_ARG%"=="--mode" (set "ARG_MODE=%~2" & shift & shift & goto :parse_args)
if /i "%CURR_ARG%"=="--backup" (set "ARG_BACKUP=Y" & shift & goto :parse_args)
if /i "%CURR_ARG%"=="--no-backup" (set "ARG_BACKUP=N" & shift & goto :parse_args)
if /i "%CURR_ARG%"=="--prune-tags" (set "ARG_PRUNE_TAGS=1" & shift & goto :parse_args)
if /i "%CURR_ARG%"=="--push" (set "ARG_PUSH=1" & shift & goto :parse_args)
if /i "%CURR_ARG%"=="--yes" (set "ARG_YES=1" & shift & goto :parse_args)
if /i "%CURR_ARG%"=="--no-pause" (set "ARG_NO_PAUSE=1" & shift & goto :parse_args)
if not defined ARG_PATH (
    if exist "%~1" set "ARG_PATH=%~1"
)
shift
goto :parse_args

:args_done

:: Check git availability
git --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Git is not installed or not in PATH.
    goto :finish_error
)

:: Resolve target repository directory
set "START_DIR=%CD%"
if defined ARG_PATH (
    set "START_DIR=%ARG_PATH%"
) else (
    if exist "%~dp0.git" (
        set "START_DIR=%~dp0"
    ) else (
        git -C "%CD%" rev-parse --is-inside-work-tree >nul 2>&1
        if errorlevel 1 (
            git -C "%~dp0" rev-parse --is-inside-work-tree >nul 2>&1
            if not errorlevel 1 set "START_DIR=%~dp0"
        )
    )
)

cd /d "%START_DIR%" 2>nul
if errorlevel 1 (
    echo [ERROR] Cannot access directory: "%START_DIR%"
    goto :finish_error
)

set "IS_WT="
for /f "delims=" %%I in ('git rev-parse --is-inside-work-tree 2^>nul') do set "IS_WT=%%I"
if /i not "%IS_WT%"=="true" (
    echo [ERROR] Not inside a Git working tree: "%CD%"
    goto :finish_error
)

set "REPO_ROOT="
for /f "delims=" %%R in ('git rev-parse --show-toplevel 2^>nul') do set "REPO_ROOT=%%R"
if not defined REPO_ROOT (
    echo [ERROR] Failed to resolve repository root.
    goto :finish_error
)
cd /d "%REPO_ROOT%"

set "GIT_DIR="
for /f "delims=" %%G in ('git rev-parse --git-dir 2^>nul') do set "GIT_DIR=%%G"
if not defined GIT_DIR (
    echo [ERROR] Failed to resolve .git directory.
    goto :finish_error
)

:: Safety check: abort if lock or mid-operation state exists
for %%F in (index.lock MERGE_HEAD REBASE_HEAD CHERRY_PICK_HEAD BISECT_LOG) do (
    set "CHK_PATH="
    for /f "delims=" %%P in ('git rev-parse --git-path %%F 2^>nul') do set "CHK_PATH=%%P"
    if defined CHK_PATH (
        if exist "%CHK_PATH%" (
            echo [ERROR] Git operation or lock in progress: %%F
            echo         Finish or abort the active Git operation before running this tool.
            goto :finish_error
        )
    )
)

set "CURR_BRANCH="
for /f "delims=" %%B in ('git symbolic-ref --short HEAD 2^>nul') do set "CURR_BRANCH=%%B"

set "HAS_HEAD=0"
git rev-parse --verify HEAD >nul 2>&1
if not errorlevel 1 set "HAS_HEAD=1"

set "COMMIT_COUNT=0"
if "%HAS_HEAD%"=="1" (
    for /f "delims=" %%C in ('git rev-list --all --count 2^>nul') do set "COMMIT_COUNT=%%C"
)

call :measure_git BEFORE
set "SIZE_BEFORE_MB=%MEASURED_TOTAL_MB%"

echo ============================================================================
echo   GIT REPOSITORY OPTIMIZER (Fast / Safe / Universal)
echo ============================================================================
echo   Repo      : "%CD%"
if defined CURR_BRANCH (
    echo   Branch    : %CURR_BRANCH%
) else (
    echo   Branch    : [DETACHED HEAD]
)
echo   Commits   : %COMMIT_COUNT% (across all local/remote refs)
echo   .git Obj  : %MEASURED_TOTAL_MB% MB (loose: %MEASURED_LOOSE_MB% MB, pack: %MEASURED_PACK_MB% MB, garbage: %MEASURED_GARBAGE_MB% MB)
echo   Objects   : %MEASURED_LOOSE_CNT% loose, %MEASURED_PACK_CNT% in-pack (%MEASURED_PACK_FILES% packs), %MEASURED_GARBAGE_CNT% garbage
echo ============================================================================

if defined ARG_MODE (
    set "CHOICE=%ARG_MODE%"
    goto :dispatch_mode
)

echo.
echo   [1] Safe Clean ^& Repack   (Keep 100%% history, no force-push needed)
echo   [2] Squash to 1 Commit    (Drop old history, keep upstream, optional push -f)
echo   [3] Scan Heavy Files      (List tracked files ^>= 1 MB in HEAD)
echo   [4] Clean Sync Remote     (For other PCs/clones: fetch + reset + prune old MB)
echo   [5] Clean Temp ^& Push -f  (Fix aborted pull/push + force push + set upstream)
echo   [0] Exit
echo.
set "CHOICE="
set /p "CHOICE=Select mode [1/2/3/4/5/0]: "

:dispatch_mode
if "%CHOICE%"=="0" goto :finish_ok
if "%CHOICE%"=="1" goto :mode_safe_clean
if "%CHOICE%"=="2" goto :mode_squash
if "%CHOICE%"=="3" goto :mode_scan_heavy
if "%CHOICE%"=="4" goto :mode_clean_sync
if "%CHOICE%"=="5" goto :mode_force_push
echo [ERROR] Invalid choice: "%CHOICE%"
goto :finish_error

:: ============================================================================
:: MODE 1: Safe Clean & Repack (preserves full commit history)
:: ============================================================================
:mode_safe_clean
echo.
echo [MODE 1] Running Safe Clean ^& Repack (history preserved)...

call :clean_tmp_objects

echo [1/4] Expiring unreachable reflog entries...
git reflog expire --expire=30.days.ago --expire-unreachable=now --all
if errorlevel 1 (
    echo [ERROR] git reflog expire failed.
    goto :finish_error
)

echo [2/4] Pruning unreachable loose objects first...
git prune --expire=now
if errorlevel 1 (
    echo [ERROR] git prune failed.
    goto :finish_error
)

echo [3/4] Repacking objects with safe memory limits...
git -c pack.window=10 -c pack.depth=10 -c pack.windowMemory=128m -c pack.packSizeLimit=512m -c core.bigFileThreshold=20m repack -a -d -l
if errorlevel 1 (
    echo [ERROR] git repack failed. Repository history was not altered.
    goto :finish_error
)

echo [4/4] Verifying repository integrity...
git fsck --connectivity-only
if errorlevel 1 (
    echo [WARN] git fsck reported warnings/errors. Please inspect output above.
)

goto :report_after

:: ============================================================================
:: MODE 5: Clean Aborted Temp Files & Force Push to Remote (git push -f -u)
:: ============================================================================
:mode_force_push
if not defined CURR_BRANCH (
    echo [ERROR] Detached HEAD detected. Please checkout a branch first.
    goto :finish_error
)
if "%HAS_HEAD%"=="0" (
    echo [ERROR] Repository has no commits yet.
    goto :finish_error
)
call :detect_remote
if not defined TARGET_REMOTE (
    echo [ERROR] No Git remote configured in this repository.
    goto :finish_error
)

if "%ARG_YES%"=="1" goto :force_push_confirmed
echo.
echo [WARNING] Mode 5 will clean aborted temp files ^(tmp_pack_*/tmp_obj_*^) and
echo           FORCE PUSH "%CURR_BRANCH%" to "%TARGET_REMOTE%/%CURR_BRANCH%".
echo           ^(Remote history will be replaced by local "%CURR_BRANCH%" history.^)
set "CONFIRM="
set /p "CONFIRM=Continue? (Y/N): "
if /i not "%CONFIRM%"=="Y" (
    echo Cancelled.
    goto :finish_ok
)

:force_push_confirmed
echo.
echo [1/3] Cleaning aborted tmp_pack_* / tmp_obj_* files...
call :clean_tmp_objects

echo [2/3] Binding upstream and force-pushing to "%TARGET_REMOTE%/%CURR_BRANCH%"...
git config "branch.%CURR_BRANCH%.remote" "%TARGET_REMOTE%"
git config "branch.%CURR_BRANCH%.merge" "refs/heads/%CURR_BRANCH%"
git push -f -u "%TARGET_REMOTE%" "%CURR_BRANCH%" --progress
if errorlevel 1 (
    echo.
    echo [ERROR] Force push failed ^(check internet / VPN / SSL certificate^).
    echo [IMPORTANT] DO NOT run "git pull" before Mode 5 succeeds,
    echo             or Git will re-download old history from remote!
    goto :finish_error
)

echo [3/3] Verifying repository state...
call :measure_git AFTER
echo.
echo ============================================================================
echo   FORCE PUSH COMPLETE
echo ============================================================================
echo   Remote      : %TARGET_REMOTE%/%CURR_BRANCH%
echo   .git Obj    : %MEASURED_TOTAL_MB% MB (loose: %MEASURED_LOOSE_MB% MB, pack: %MEASURED_PACK_MB% MB, garbage: %MEASURED_GARBAGE_MB% MB)
echo   Status      : Upstream linked. Future pull/push work normally.
echo ============================================================================
goto :finish_ok

:: ============================================================================
:: MODE 2: Squash to 1 Commit (Maximum MB Reduction)
:: ============================================================================
:mode_squash
if not defined CURR_BRANCH (
    echo [ERROR] Detached HEAD detected. Please checkout a branch before squashing.
    goto :finish_error
)
call :detect_remote

if "%ARG_YES%"=="1" goto :squash_confirmed
echo.
echo [WARNING] Mode 2 will permanently remove all local commit history and
echo           local remote-tracking cache refs (refs/remotes/*), keeping only
echo           the current working tree as 1 clean commit on "%CURR_BRANCH%".
echo           (Files in your working folder will NOT be deleted.)
set "CONFIRM="
set /p "CONFIRM=Continue? (Y/N): "
if /i not "%CONFIRM%"=="Y" (
    echo Cancelled.
    goto :finish_ok
)

:squash_confirmed
set "DO_BACKUP=%ARG_BACKUP%"
if not defined DO_BACKUP (
    set "DO_BACKUP=N"
    set /p "DO_BACKUP=Backup .git folder before squashing? (Y/N, default N): "
)

set "BACKUP_DIR="
if /i "%DO_BACKUP%"=="Y" (
    for %%I in ("%CD%\..") do set "PARENT_DIR=%%~fI"
    for %%N in ("%CD%") do set "REPO_NAME=%%~nxN"
    call :make_timestamp
    call :run_backup
    if errorlevel 1 goto :finish_error
)

echo.
echo [1/7] Creating orphan branch...
git checkout --orphan _opt_squash_tmp_
if errorlevel 1 (
    echo [ERROR] Could not create orphan branch.
    goto :finish_error
)

echo [2/7] Staging all current files and creating single commit...
git add -A
if errorlevel 1 goto :rollback_squash
set "GIT_UNAME="
for /f "delims=" %%U in ('git config user.name 2^>nul') do set "GIT_UNAME=%%U"
set "GIT_UEMAIL="
for /f "delims=" %%E in ('git config user.email 2^>nul') do set "GIT_UEMAIL=%%E"
set "NEED_LOCAL_ID=0"
if not defined GIT_UNAME set "NEED_LOCAL_ID=1"
if not defined GIT_UEMAIL set "NEED_LOCAL_ID=1"
if "%NEED_LOCAL_ID%"=="0" (
    git commit -m "Squashed initial commit"
) else (
    git -c user.name="Local User" -c user.email="local@localhost" commit -m "Squashed initial commit"
)
if errorlevel 1 goto :rollback_squash
git rev-parse --verify HEAD >nul 2>&1
if errorlevel 1 goto :rollback_squash

echo [3/7] Replacing old local branches and renaming to "%CURR_BRANCH%"...
for /f "delims=" %%B in ('git for-each-ref --format="%%(refname)" refs/heads/') do (
    if /i not "%%B"=="refs/heads/_opt_squash_tmp_" (
        git update-ref -d "%%B"
    )
)
git branch -m "%CURR_BRANCH%"
if errorlevel 1 (
    echo [ERROR] Failed to rename temporary branch to "%CURR_BRANCH%".
    goto :finish_error
)
if defined TARGET_REMOTE (
    git config "branch.%CURR_BRANCH%.remote" "%TARGET_REMOTE%"
    git config "branch.%CURR_BRANCH%.merge" "%OLD_MERGE_REF%"
)

echo [4/7] Clearing stale remote-tracking cache refs (refs/remotes/*)...
for /f "delims=" %%R in ('git remote 2^>nul') do (
    git update-ref -d --no-deref "refs/remotes/%%R/HEAD" >nul 2>&1
)
for /f "delims=" %%R in ('git for-each-ref --format="%%(refname)" refs/remotes/') do (
    git update-ref -d --no-deref "%%R"
)

:: Check tags (tags pin old commits if kept)
set "TAG_COUNT=0"
for /f "delims=" %%T in ('git tag 2^>nul') do set /a TAG_COUNT+=1
if %TAG_COUNT% LEQ 0 goto :after_tags

set "DEL_TAGS=N"
if "%ARG_PRUNE_TAGS%"=="1" set "DEL_TAGS=Y"
if "%ARG_PRUNE_TAGS%"=="1" goto :apply_tag_choice
if "%ARG_YES%"=="1" goto :apply_tag_choice
echo [INFO] Found %TAG_COUNT% local tag^(s^) that still pin old history.
set /p "DEL_TAGS=Delete local tags so old commits can be purged? (Y/N, default N): "
:apply_tag_choice
if /i "%DEL_TAGS%"=="Y" (
    for /f "delims=" %%T in ('git tag 2^>nul') do git tag -d "%%T" >nul
)

:after_tags
echo [5/7] Expiring reflogs, stashes, and temporary state files...
git stash clear >nul 2>&1
git reflog expire --expire=now --all
for %%S in (ORIG_HEAD FETCH_HEAD MERGE_HEAD) do (
    set "ST_PATH="
    for /f "delims=" %%P in ('git rev-parse --git-path %%S 2^>nul') do set "ST_PATH=%%P"
    if defined ST_PATH (
        if exist "%ST_PATH%" del /f /q "%ST_PATH%" >nul 2>&1
    )
)
call :clean_tmp_objects
git prune --expire=now
if errorlevel 1 (
    echo [ERROR] git prune failed.
    goto :finish_error
)

echo [6/7] Repacking single commit with memory-safe settings (no --aggressive)...
git -c pack.window=5 -c pack.depth=5 -c pack.windowMemory=128m -c pack.packSizeLimit=512m -c core.bigFileThreshold=20m repack -a -d -f
if errorlevel 1 (
    echo [ERROR] git repack failed.
    goto :finish_error
)

echo [7/7] Verifying repository integrity...
git fsck --connectivity-only
if errorlevel 1 (
    echo [WARN] git fsck reported warnings/errors.
)

goto :report_after

:: ============================================================================
:: MODE 5: Clean Aborted Temp Files & Force Push to Remote (git push -f -u)
:: ============================================================================
:mode_force_push
if not defined CURR_BRANCH (
    echo [ERROR] Detached HEAD detected. Please checkout a branch first.
    goto :finish_error
)
if "%HAS_HEAD%"=="0" (
    echo [ERROR] Repository has no commits yet.
    goto :finish_error
)
call :detect_remote
if not defined TARGET_REMOTE (
    echo [ERROR] No Git remote configured in this repository.
    goto :finish_error
)

if "%ARG_YES%"=="1" goto :force_push_confirmed
echo.
echo [WARNING] Mode 5 will clean aborted temp files ^(tmp_pack_*/tmp_obj_*^) and
echo           FORCE PUSH "%CURR_BRANCH%" to "%TARGET_REMOTE%/%CURR_BRANCH%".
echo           ^(Remote history will be replaced by local "%CURR_BRANCH%" history.^)
set "CONFIRM="
set /p "CONFIRM=Continue? (Y/N): "
if /i not "%CONFIRM%"=="Y" (
    echo Cancelled.
    goto :finish_ok
)

:force_push_confirmed
echo.
echo [1/3] Cleaning aborted tmp_pack_* / tmp_obj_* files...
call :clean_tmp_objects

echo [2/3] Binding upstream and force-pushing to "%TARGET_REMOTE%/%CURR_BRANCH%"...
git config "branch.%CURR_BRANCH%.remote" "%TARGET_REMOTE%"
git config "branch.%CURR_BRANCH%.merge" "refs/heads/%CURR_BRANCH%"
git push -f -u "%TARGET_REMOTE%" "%CURR_BRANCH%" --progress
if errorlevel 1 (
    echo.
    echo [ERROR] Force push failed ^(check internet / VPN / SSL certificate^).
    echo [IMPORTANT] DO NOT run "git pull" before Mode 5 succeeds,
    echo             or Git will re-download old history from remote!
    goto :finish_error
)

echo [3/3] Verifying repository state...
call :measure_git AFTER
echo.
echo ============================================================================
echo   FORCE PUSH COMPLETE
echo ============================================================================
echo   Remote      : %TARGET_REMOTE%/%CURR_BRANCH%
echo   .git Obj    : %MEASURED_TOTAL_MB% MB (loose: %MEASURED_LOOSE_MB% MB, pack: %MEASURED_PACK_MB% MB, garbage: %MEASURED_GARBAGE_MB% MB)
echo   Status      : Upstream linked. Future pull/push work normally.
echo ============================================================================
goto :finish_ok

:rollback_squash
echo [ERROR] Commit failed during squash. Rolling back to "%CURR_BRANCH%"...
git symbolic-ref HEAD "refs/heads/%CURR_BRANCH%" >nul 2>&1
git reset --mixed >nul 2>&1
git branch -D _opt_squash_tmp_ >nul 2>&1
goto :finish_error

:: ============================================================================
:: MODE 3: Scan Heavy Tracked Files (>= 1 MB)
:: ============================================================================
:mode_scan_heavy
echo.
echo [MODE 3] Scanning tracked files ^>= 1 MB in HEAD...
if "%HAS_HEAD%"=="0" (
    echo   Repository has no commits yet.
    goto :finish_ok
)
set "HEAVY_CNT=0"
set "HEAVY_SUM_MB=0"
for /f "tokens=4*" %%A in ('git ls-tree -r -l HEAD 2^>nul') do (
    call :detect_remote
set "TARGET_REMOTE="
set "OLD_MERGE_REF="
for /f "delims=" %%R in ('git config --get "branch.%CURR_BRANCH%.remote" 2^>nul') do set "TARGET_REMOTE=%%R"
for /f "delims=" %%M in ('git config --get "branch.%CURR_BRANCH%.merge" 2^>nul') do set "OLD_MERGE_REF=%%M"
if not defined OLD_MERGE_REF set "OLD_MERGE_REF=refs/heads/%CURR_BRANCH%"
if not defined TARGET_REMOTE (
    git remote get-url origin >nul 2>&1
    if not errorlevel 1 set "TARGET_REMOTE=origin"
)
if not defined TARGET_REMOTE (
    for /f "delims=" %%R in ('git remote 2^>nul') do (
        if not defined TARGET_REMOTE set "TARGET_REMOTE=%%R"
    )
)
goto :eof

:print_if_heavy "%%A" "%%B"
)
echo ----------------------------------------------------------------------------
echo   Files ^>= 1 MB : %HEAVY_CNT%   ^(Approx total: %HEAVY_SUM_MB% MB^)
echo   Note: Git cannot shrink smaller than the compressed size of tracked files.
echo         Exclude large binaries/archives via .gitignore if not needed in Git.
goto :finish_ok

:: ============================================================================
:: MODE 4: Clean Sync from Remote (for other PCs/clones after a squash+push -f)
:: ============================================================================
:mode_clean_sync
if not defined CURR_BRANCH (
    echo [ERROR] Detached HEAD detected. Please checkout a branch first.
    goto :finish_error
)
call :detect_remote
if not defined TARGET_REMOTE (
    echo [ERROR] No Git remote configured in this repository.
    goto :finish_error
)

if "%ARG_YES%"=="1" goto :sync_confirmed
echo.
echo [WARNING] Mode 4 will fetch "%TARGET_REMOTE%/%CURR_BRANCH%" and hard-reset local
echo           branch "%CURR_BRANCH%" to match remote ^(discarding uncommitted local
echo           changes^), then purge old history to reduce .git size.
set "CONFIRM="
set /p "CONFIRM=Continue? (Y/N): "
if /i not "%CONFIRM%"=="Y" (
    echo Cancelled.
    goto :finish_ok
)

:sync_confirmed
echo.
echo [1/5] Fetching clean branch from "%TARGET_REMOTE%"...
git fetch "%TARGET_REMOTE%" "%CURR_BRANCH%"
if errorlevel 1 (
    echo [ERROR] git fetch failed. Local repository was not modified.
    goto :finish_error
)

echo [2/5] Resetting "%CURR_BRANCH%" to remote commit and binding upstream...
git reset --hard FETCH_HEAD
if errorlevel 1 (
    echo [ERROR] git reset --hard failed.
    goto :finish_error
)
git update-ref "refs/remotes/%TARGET_REMOTE%/%CURR_BRANCH%" HEAD
git config "branch.%CURR_BRANCH%.remote" "%TARGET_REMOTE%"
git config "branch.%CURR_BRANCH%.merge" "refs/heads/%CURR_BRANCH%"

echo [3/5] Expiring old reflogs and pruning unreachable history...
git reflog expire --expire=now --all
call :clean_tmp_objects
git prune --expire=now
if errorlevel 1 (
    echo [ERROR] git prune failed.
    goto :finish_error
)

echo [4/5] Repacking objects with safe memory limits...
git -c pack.window=10 -c pack.depth=10 -c pack.windowMemory=128m -c pack.packSizeLimit=512m -c core.bigFileThreshold=20m repack -a -d -l
if errorlevel 1 (
    echo [ERROR] git repack failed.
    goto :finish_error
)

echo [5/5] Verifying repository integrity...
git fsck --connectivity-only
if errorlevel 1 (
    echo [WARN] git fsck reported warnings/errors.
)

goto :report_after

:: ============================================================================
:: MODE 5: Clean Aborted Temp Files & Force Push to Remote (git push -f -u)
:: ============================================================================
:mode_force_push
if not defined CURR_BRANCH (
    echo [ERROR] Detached HEAD detected. Please checkout a branch first.
    goto :finish_error
)
if "%HAS_HEAD%"=="0" (
    echo [ERROR] Repository has no commits yet.
    goto :finish_error
)
call :detect_remote
if not defined TARGET_REMOTE (
    echo [ERROR] No Git remote configured in this repository.
    goto :finish_error
)

if "%ARG_YES%"=="1" goto :force_push_confirmed
echo.
echo [WARNING] Mode 5 will clean aborted temp files ^(tmp_pack_*/tmp_obj_*^) and
echo           FORCE PUSH "%CURR_BRANCH%" to "%TARGET_REMOTE%/%CURR_BRANCH%".
echo           ^(Remote history will be replaced by local "%CURR_BRANCH%" history.^)
set "CONFIRM="
set /p "CONFIRM=Continue? (Y/N): "
if /i not "%CONFIRM%"=="Y" (
    echo Cancelled.
    goto :finish_ok
)

:force_push_confirmed
echo.
echo [1/3] Cleaning aborted tmp_pack_* / tmp_obj_* files...
call :clean_tmp_objects

echo [2/3] Binding upstream and force-pushing to "%TARGET_REMOTE%/%CURR_BRANCH%"...
git config "branch.%CURR_BRANCH%.remote" "%TARGET_REMOTE%"
git config "branch.%CURR_BRANCH%.merge" "refs/heads/%CURR_BRANCH%"
git push -f -u "%TARGET_REMOTE%" "%CURR_BRANCH%" --progress
if errorlevel 1 (
    echo.
    echo [ERROR] Force push failed ^(check internet / VPN / SSL certificate^).
    echo [IMPORTANT] DO NOT run "git pull" before Mode 5 succeeds,
    echo             or Git will re-download old history from remote!
    goto :finish_error
)

echo [3/3] Verifying repository state...
call :measure_git AFTER
echo.
echo ============================================================================
echo   FORCE PUSH COMPLETE
echo ============================================================================
echo   Remote      : %TARGET_REMOTE%/%CURR_BRANCH%
echo   .git Obj    : %MEASURED_TOTAL_MB% MB (loose: %MEASURED_LOOSE_MB% MB, pack: %MEASURED_PACK_MB% MB, garbage: %MEASURED_GARBAGE_MB% MB)
echo   Status      : Upstream linked. Future pull/push work normally.
echo ============================================================================
goto :finish_ok

:: ============================================================================
:: Subroutines
:: ============================================================================
:detect_remote
set "TARGET_REMOTE="
set "OLD_MERGE_REF="
for /f "delims=" %%R in ('git config --get "branch.%CURR_BRANCH%.remote" 2^>nul') do set "TARGET_REMOTE=%%R"
for /f "delims=" %%M in ('git config --get "branch.%CURR_BRANCH%.merge" 2^>nul') do set "OLD_MERGE_REF=%%M"
if not defined OLD_MERGE_REF set "OLD_MERGE_REF=refs/heads/%CURR_BRANCH%"
if not defined TARGET_REMOTE (
    git remote get-url origin >nul 2>&1
    if not errorlevel 1 set "TARGET_REMOTE=origin"
)
if not defined TARGET_REMOTE (
    for /f "delims=" %%R in ('git remote 2^>nul') do (
        if not defined TARGET_REMOTE set "TARGET_REMOTE=%%R"
    )
)
goto :eof

:print_if_heavy
set "F_BYTES=%~1"
set "F_PATH=%~2"
if "%F_BYTES%"=="-" goto :eof
:: Quick digit-length filter: < 7 digits is < 1,000,000 bytes
set "DIG7=%F_BYTES:~6,1%"
if "%DIG7%"=="" goto :eof
:: If >= 10 digits (>= 1 GB) or <= 9 digits use safe arithmetic
set "DIG10=%F_BYTES:~9,1%"
if not "%DIG10%"=="" (
    set "F_MB=1024+"
) else (
    set /a "F_MB=%F_BYTES% / 1048576"
)
if "%F_MB%"=="0" goto :eof
set /a "HEAVY_CNT+=1"
if not "%F_MB%"=="1024+" set /a "HEAVY_SUM_MB+=F_MB"
echo   %F_MB% MB	%F_PATH%
goto :eof

:clean_tmp_objects
set "OBJ_DIR="
for /f "delims=" %%O in ('git rev-parse --git-path objects 2^>nul') do set "OBJ_DIR=%%O"
if not defined OBJ_DIR goto :eof
if not exist "%OBJ_DIR%" goto :eof
set "TMP_REMOVED=0"
for /f "delims=" %%F in ('dir /b /s /a-d "%OBJ_DIR%\tmp_obj_*" "%OBJ_DIR%\tmp_pack_*" 2^>nul') do (
    del /f /q "%%F" >nul 2>&1
    if not exist "%%F" set /a TMP_REMOVED+=1
)
if %TMP_REMOVED% GTR 0 echo   Removed %TMP_REMOVED% orphaned tmp object/pack file^(s^).
goto :eof

:measure_git
set "M_LOOSE_CNT=0"
set "M_LOOSE_KB=0"
set "M_PACK_CNT=0"
set "M_PACKS=0"
set "M_PACK_KB=0"
set "M_GARB_CNT=0"
set "M_GARB_KB=0"
for /f "tokens=1,2 delims=: " %%K in ('git count-objects -v 2^>nul') do (
    if "%%K"=="count" set "M_LOOSE_CNT=%%L"
    if "%%K"=="size" set "M_LOOSE_KB=%%L"
    if "%%K"=="in-pack" set "M_PACK_CNT=%%L"
    if "%%K"=="packs" set "M_PACKS=%%L"
    if "%%K"=="size-pack" set "M_PACK_KB=%%L"
    if "%%K"=="garbage" set "M_GARB_CNT=%%L"
    if "%%K"=="size-garbage" set "M_GARB_KB=%%L"
)
set /a "M_TOTAL_KB=%M_LOOSE_KB% + %M_PACK_KB% + %M_GARB_KB%"
set /a "MEASURED_TOTAL_MB=%M_TOTAL_KB% / 1024"
set /a "MEASURED_LOOSE_MB=%M_LOOSE_KB% / 1024"
set /a "MEASURED_PACK_MB=%M_PACK_KB% / 1024"
set /a "MEASURED_GARBAGE_MB=%M_GARB_KB% / 1024"
set "MEASURED_LOOSE_CNT=%M_LOOSE_CNT%"
set "MEASURED_PACK_CNT=%M_PACK_CNT%"
set "MEASURED_PACK_FILES=%M_PACKS%"
set "MEASURED_GARBAGE_CNT=%M_GARB_CNT%"
goto :eof

:make_timestamp
set "TS_RAW=%DATE%_%TIME%"
set "TS_CLEAN=%TS_RAW: =0%"
set "TS_CLEAN=%TS_CLEAN:/=-%"
set "TS_CLEAN=%TS_CLEAN::=-%"
set "TS_CLEAN=%TS_CLEAN:.=-%"
set "TS_CLEAN=%TS_CLEAN:,=-%"
goto :eof

:run_backup
set "BACKUP_DIR=%PARENT_DIR%\%REPO_NAME%_git_backup_%TS_CLEAN%"
echo [BACKUP] Copying .git to "%BACKUP_DIR%"...
if not exist "%BACKUP_DIR%" mkdir "%BACKUP_DIR%" >nul 2>&1
xcopy "%GIT_DIR%" "%BACKUP_DIR%\" /E /I /H /Q >nul
if errorlevel 1 (
    echo [ERROR] Backup failed. Aborting to keep repository safe.
    exit /b 1
)
attrib -h "%BACKUP_DIR%" >nul 2>&1
echo [BACKUP] Done.
exit /b 0

:report_after
call :measure_git AFTER
set /a "SAVED_MB=%SIZE_BEFORE_MB% - %MEASURED_TOTAL_MB%"
set "NEW_COMMITS=0"
git rev-parse --verify HEAD >nul 2>&1
if not errorlevel 1 (
    for /f "delims=" %%C in ('git rev-list --all --count 2^>nul') do set "NEW_COMMITS=%%C"
)
echo.
echo ============================================================================
echo   OPTIMIZATION COMPLETE
echo ============================================================================
echo   .git Before : %SIZE_BEFORE_MB% MB
echo   .git After  : %MEASURED_TOTAL_MB% MB (loose: %MEASURED_LOOSE_MB% MB, pack: %MEASURED_PACK_MB% MB, garbage: %MEASURED_GARBAGE_MB% MB)
echo   Saved       : %SAVED_MB% MB
echo   Commits now : %NEW_COMMITS%
if defined BACKUP_DIR echo   Backup path : "%BACKUP_DIR%"
echo ============================================================================
if not "%CHOICE%"=="2" goto :finish_ok
if not defined TARGET_REMOTE goto :finish_ok
set "DO_PUSH=N"
if "%ARG_PUSH%"=="1" set "DO_PUSH=Y"
if "%ARG_PUSH%"=="1" goto :maybe_push_after_squash
if "%ARG_YES%"=="1" goto :maybe_push_after_squash
echo.
set /p "DO_PUSH=Push ^& set upstream to %TARGET_REMOTE%/%CURR_BRANCH% now (git push -f -u)? (Y/N, default N): "
goto :maybe_push_after_squash

:maybe_push_after_squash
if /i not "%DO_PUSH%"=="Y" (
    echo   [INFO] Upstream configured. Run Mode [5] or the command below to update remote:
    echo          git push -f -u %TARGET_REMOTE% %CURR_BRANCH%
    echo   [IMPORTANT] DO NOT run "git pull" before pushing, or Git may download old MB back!
    goto :finish_ok
)
echo.
echo [PUSH] Pushing squashed commit to %TARGET_REMOTE%/%CURR_BRANCH%...
git push -f -u "%TARGET_REMOTE%" "%CURR_BRANCH%" --progress
if errorlevel 1 (
    echo [WARN] git push failed. Local optimization is already complete.
    echo        DO NOT run "git pull" yet! Fix network/SSL and run Mode [5] later.
    goto :finish_ok
)
echo [PUSH] Remote updated and upstream linked. Future pull/push work normally.
goto :finish_ok

:finish_ok
if "%ARG_NO_PAUSE%"=="0" pause
exit /b 0

:finish_error
if "%ARG_NO_PAUSE%"=="0" pause
exit /b 1

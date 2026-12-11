@echo off
chcp 65001 >nul
cd /d "%~dp0"
python backup_control_files.py %*
if errorlevel 1 pause

@echo off
chcp 65001 >nul
cd /d "%~dp0"
python vault_repair_and_audit.py --auto-if-needed
python offline_lookup_app.py
if errorlevel 1 pause

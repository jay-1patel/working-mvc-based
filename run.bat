@echo off
cd /d "%~dp0"
set HF_HUB_OFFLINE=1
set TRANSFORMERS_OFFLINE=1

echo ========================================================
echo  Starting WhatsApp Chatbot on http://localhost:9000
echo  Opening Frontend Login Page: http://localhost:9000/admin
echo ========================================================

:: Automatically open the login page in the default web browser
start http://localhost:9000/admin

:: Run backend using project virtual environment
".venv\Scripts\python.exe" backend/main.py
pause

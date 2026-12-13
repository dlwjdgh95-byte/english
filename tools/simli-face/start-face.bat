@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PY=C:\Users\lower\english\.venv\Scripts\python.exe
if not exist "%PY%" set PY=python
start "Simli 얼굴 서버" /min "%PY%" server.py
timeout /t 2 /nobreak >nul
start "" msedge --app=http://localhost:8765 --user-data-dir="%LOCALAPPDATA%\simli-face-edge" --autoplay-policy=no-user-gesture-required --disable-background-timer-throttling --disable-renderer-backgrounding --disable-backgrounding-occluded-windows --window-size=720,820

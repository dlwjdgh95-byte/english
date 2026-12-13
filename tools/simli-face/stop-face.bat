@echo off
chcp 65001 >nul
rem 얼굴 서버를 끄고 소리를 원래대로 (Claude 소리는 Windows 기본 장치로)
curl -s -X POST http://127.0.0.1:8765/quit >nul 2>&1
set D=%~dp0
if not exist "%D%svcl.exe" set D=%USERPROFILE%\Desktop\simli-face\
if exist "%D%svcl.exe" "%D%svcl.exe" /SetListenToThisDevice "CABLE Output" 1
if exist "%D%svcl.exe" "%D%svcl.exe" /SetAppDefault DefaultRenderDevice all claude.exe
echo 얼굴을 끄고 소리를 원래대로 돌렸어요. Claude 소리는 이제 Windows 기본 장치로 나와요. 얼굴 창은 닫아도 돼요.
timeout /t 3 >nul

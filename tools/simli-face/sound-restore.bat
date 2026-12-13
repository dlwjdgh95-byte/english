@echo off
chcp 65001 >nul
rem 입과 소리 맞추기 뒤 Claude 소리가 안 들릴 때: CABLE Output의 "이 장치로 듣기"를 다시 켬
set D=%~dp0
if not exist "%D%svcl.exe" set D=%USERPROFILE%\Desktop\simli-face\
if exist "%D%svcl.exe" (
  "%D%svcl.exe" /SetListenToThisDevice "CABLE Output" 1
  echo Claude 소리를 원래대로 돌렸어요.
) else (
  echo svcl.exe가 없어요. 소리 설정 - 녹음 - CABLE Output - 속성 - 수신 - "이 장치로 듣기"를 켜 주세요.
  start "" mmsys.cpl
)
timeout /t 3 >nul

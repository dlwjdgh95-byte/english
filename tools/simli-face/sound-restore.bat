@echo off
chcp 65001 >nul
rem 이 도구가 바꾼 소리 설정을 모두 되돌림: CABLE Output의 "이 장치로 듣기" 켬 + Claude 소리를 Windows 기본 장치로
set D=%~dp0
if not exist "%D%svcl.exe" set D=%USERPROFILE%\Desktop\simli-face\
if exist "%D%svcl.exe" (
  "%D%svcl.exe" /SetListenToThisDevice "CABLE Output" 1
  "%D%svcl.exe" /SetAppDefault DefaultRenderDevice all claude.exe
  echo 소리를 원래대로 돌렸어요. Claude 소리는 이제 Windows 기본 장치로 나와요.
) else (
  echo svcl.exe가 없어요. 소리 설정 - 녹음 - CABLE Output - 속성 - 수신 - "이 장치로 듣기"를 켜 주세요.
  echo 그리고 설정 - 시스템 - 소리 - 볼륨 믹서에서 Claude 출력 장치를 "기본값"으로 바꿔 주세요.
  start "" mmsys.cpl
)
timeout /t 3 >nul

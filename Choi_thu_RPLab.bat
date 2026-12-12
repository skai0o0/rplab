@echo off
setlocal
cd /d "%~dp0" || exit /b 1
title RP Lab - Ben Nghe
python -B -m webui.playtest %*
if errorlevel 1 (
  echo Khong the mo ban choi thu. Kiem tra Python va cong ket noi o tren.
  pause
  exit /b 1
)

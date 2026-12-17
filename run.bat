@echo off
chcp 65001 > nul
title RP Lab
cd /d "%~dp0"
rem RP Lab on this machine: the React app at http://127.0.0.1:7861/app/ (build it once: cd webapp, npm ci, npm run build).
rem First run only: py -3 web/v4_app.py vault create --name "Ten" --owner
set PORT=7861
where py >nul 2>nul
if %errorlevel%==0 (set PYCMD=py -3) else (set PYCMD=python)
start "" http://127.0.0.1:%PORT%/app/
%PYCMD% web/v4_app.py --host 127.0.0.1 --port %PORT%
pause

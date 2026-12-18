@echo off
title MBK Scanner
rem Double-clic : ouvre l'interface MBK Scanner dans le navigateur.
cd /d "%~dp0"
python dashboard.py
pause

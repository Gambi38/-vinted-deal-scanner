@echo off
title MBK Scanner
rem Double-clic : ouvre l'interface MBK Scanner dans le navigateur.
cd /d "%~dp0"
rem --mobile : accessible aussi depuis l'iPhone / iPad sur le même Wi-Fi (avec code d'accès)
python dashboard.py --mobile
pause

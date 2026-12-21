@echo off
title MBK Scanner
rem Double-clic : ouvre l'interface MBK Scanner dans le navigateur.
cd /d "%~dp0"
rem --mobile : accessible aussi depuis l'iPhone / iPad sur le même Wi-Fi (avec code d'accès)
rem --autostart : le scanner tourne en continu et repart tout seul après un refus de Vinted
python dashboard.py --mobile --autostart
pause

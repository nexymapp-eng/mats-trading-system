@echo off
title MATS - Multi-Agent Trading System Startup
echo Starting MATS Agents...
cd /d "f:\Trading"
:: Use the project's virtual environment python to run the launcher
".venv\Scripts\python.exe" "scripts\run_all_agents.py"
pause

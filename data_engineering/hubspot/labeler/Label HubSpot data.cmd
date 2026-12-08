@echo off
rem Double-click to start the HubSpot labeller. It opens in your browser; keep this window open while you label.
title HubSpot labeller
cd /d "%~dp0"
"%~dp0..\..\..\.venv\Scripts\python.exe" labeler.py %*
if errorlevel 1 pause

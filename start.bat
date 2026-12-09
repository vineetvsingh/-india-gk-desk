@echo off
rem Starts a local web server for India GK Desk and opens it in the browser.
rem Close this window to stop the server.
cd /d "%~dp0"
start "" http://localhost:8000
python -m http.server 8000

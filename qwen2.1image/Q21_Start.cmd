@echo off
setlocal
cd /d "%~dp0"
set "Q21_HOME=%~dp0"
if not exist "%Q21_HOME%ComfyUI_windows_portable\python_embeded\python.exe" set "Q21_HOME=D:\qwen2.1image\"
"%Q21_HOME%ComfyUI_windows_portable\python_embeded\python.exe" -s -X utf8 "%Q21_HOME%q21_start.py" %*
if errorlevel 1 pause

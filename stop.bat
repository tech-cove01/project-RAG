@echo off
powershell -ExecutionPolicy Bypass -NoExit -File "%~dp0stop.ps1" %*

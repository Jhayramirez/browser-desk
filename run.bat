@echo off
setlocal
cd /d "%~dp0"
title Browser desk

call :find_python
if not defined PYEXE (
  echo Python is missing. Setting up a small copy inside this folder...
  call :install_portable
  call :find_python
)
if not defined PYEXE (
  echo Python could not be set up. Install it from https://www.python.org/downloads/ and run this again.
  pause
  exit /b 1
)

"%PYEXE%" desk.py %*
echo.
pause
exit /b 0

:find_python
set "PYEXE="
call :try_python "%~dp0.python\python.exe"
if defined PYEXE goto :eof
for /f "delims=" %%I in ('py -3 -c "import sys; print(sys.executable)" 2^>nul') do call :try_python "%%I"
if defined PYEXE goto :eof
for /f "delims=" %%I in ('python -c "import sys; print(sys.executable)" 2^>nul') do call :try_python "%%I"
goto :eof

:try_python
if not exist "%~1" goto :eof
"%~1" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>&1
if errorlevel 1 goto :eof
set "PYEXE=%~1"
goto :eof

:install_portable
set "PYZIP=%TEMP%\browser-desk-python.zip"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; [Net.ServicePointManager]::SecurityProtocol='Tls12'; Invoke-WebRequest -UseBasicParsing 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip' -OutFile '%PYZIP%'; Expand-Archive -LiteralPath '%PYZIP%' -DestinationPath '%~dp0.python' -Force"
goto :eof

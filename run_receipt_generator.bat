@echo off
setlocal
cd /d "%~dp0"

set "EXE=%~dp0dist\ReceiptGenerator\ReceiptGenerator.exe"
set "PYW=C:\Python314\pythonw.exe"
set "PY=C:\Python314\python.exe"

if exist "%EXE%" (
    start "" "%EXE%"
    exit /b 0
)

if exist "%PYW%" (
    start "" "%PYW%" "%~dp0receipt_generator_app.pyw"
    exit /b 0
)

if exist "%PY%" (
    "%PY%" "%~dp0receipt_generator_app.py"
    exit /b %ERRORLEVEL%
)

py -3 "%~dp0receipt_generator_app.py"
if %ERRORLEVEL% EQU 0 exit /b 0

python "%~dp0receipt_generator_app.py"

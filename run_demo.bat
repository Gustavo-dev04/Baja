@echo off
REM ScanParts - demo no notebook (OpenVINO). Duplo clique ou rode no terminal.
REM Uso: run_demo.bat [fonte] [dispositivo]   ex.: run_demo.bat 0 AUTO   |   run_demo.bat demo_imagens CPU
cd /d "%~dp0"
if not exist .venv\Scripts\activate.bat (
    echo [ERRO] Ambiente .venv nao encontrado. Siga o README_PC.md ^(passo 2^).
    pause
    exit /b 1
)
call .venv\Scripts\activate.bat
set FONTE=%1
if "%FONTE%"=="" set FONTE=0
set DISP=%2
if "%DISP%"=="" set DISP=AUTO
python demo.py --source %FONTE% --backend openvino --device %DISP% --fallback demo_imagens
if errorlevel 1 (
    echo.
    echo [AVISO] A demo saiu com erro. Tentando de novo na CPU com as imagens de exemplo...
    python demo.py --source demo_imagens --backend openvino --device CPU
)
pause

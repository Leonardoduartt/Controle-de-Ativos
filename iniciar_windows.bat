@echo off
setlocal
cd /d %~dp0

rem Python precisa estar instalado (python.org, marcando "Add python.exe to PATH")
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERRO] Python nao encontrado. Instale em https://www.python.org/downloads/
    echo        marcando "Add python.exe to PATH", e rode este arquivo de novo.
    pause
    exit /b 1
)

if not exist .env (
    echo [ERRO] Arquivo .env nao encontrado em %~dp0
    echo        O pacote nao traz chaves. Copie .env.example para .env, preencha as chaves
    echo        e rode:  .venv\Scripts\python.exe segredos.py proteger
    pause
    exit /b 1
)

rem .venv copiada de outra maquina aponta para o Python de la e nao funciona aqui: recria
if exist .venv (
    .venv\Scripts\python.exe -c "import sys" >nul 2>&1
    if errorlevel 1 (
        echo Ambiente .venv veio de outra maquina; recriando...
        rmdir /s /q .venv
    )
)
if not exist .venv (python -m venv .venv)
call .venv\Scripts\activate
pip install -q --require-hashes -r requirements.txt
set PORTA=5000
for /f "usebackq tokens=1,* delims==" %%a in (".env") do if /i "%%a"=="PORT" set PORTA=%%b
rem abre o navegador só depois de o servidor ter tempo de subir
start "" /b cmd /c "ping -n 4 127.0.0.1 >nul & start http://localhost:%PORTA%"
python app.py
pause

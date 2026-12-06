@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Emissor NFS-e - nao feche esta janela

where python >nul 2>nul
if errorlevel 1 (
  echo.
  echo  O Python nao esta instalado.
  echo  Instale em https://www.python.org/downloads/  ^(marque "Add Python to PATH"^)
  echo  e depois abra este arquivo de novo.
  pause
  exit /b
)

if not exist ".instalado" (
  echo Primeira vez: instalando componentes, aguarde alguns minutos...
  python -m pip install --upgrade pip
  python -m pip install -r requirements.txt || goto erro
  python -m playwright install chromium || goto erro
  echo ok> .instalado
)

python app.py
pause
exit /b

:erro
echo.
echo  Deu erro na instalacao. Tire um print desta janela e me mande.
pause

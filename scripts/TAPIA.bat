@echo off
rem ---------------------------------------------------------------
rem  TAPIA - arranque en modo visible
rem
rem  Para el uso diario, usa el acceso directo del escritorio: abre
rem  TAPIA en su propia ventana y sin consola. Crealo una vez con
rem  scripts\crear_acceso_directo.ps1
rem
rem  Este fichero hace lo mismo pero dejando los mensajes a la vista,
rem  que es lo que hace falta cuando algo no arranca.
rem ---------------------------------------------------------------

cd /d "%~dp0.."
title TAPIA

where python >nul 2>nul
if errorlevel 1 (
    echo.
    echo No se encuentra Python en este equipo.
    echo Instalalo desde python.org y marca "Add Python to PATH".
    echo.
    pause
    exit /b 1
)

python -c "import streamlit" >nul 2>nul
if errorlevel 1 (
    echo.
    echo Faltan las dependencias. Instalalas con:
    echo     python -m pip install -r requirements.txt
    echo.
    pause
    exit /b 1
)

echo.
echo   Iniciando TAPIA...
echo   Se abrira en su propia ventana. Cierrala para detener el servidor.
echo.

python scripts\tapia_app.py

if errorlevel 1 (
    echo.
    echo TAPIA se ha detenido con un error.
    pause
)

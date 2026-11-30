@echo off
rem Arrastra una imagen GeoTIFF (o una carpeta con imagenes) sobre este archivo,
rem o ejecuta en una terminal:  delimitar.bat foto.tif [--dem dem.tif]
setlocal
chcp 65001 >nul
set "AQUI=%~dp0"
rem Python: primero el entorno propio de esta carpeta, luego el del proyecto, luego el del sistema.
set "PY=%AQUI%.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=%AQUI%..\.venv-ml\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
if "%~1"=="" goto ayuda
"%PY%" "%AQUI%delimitar.py" %*
echo.
echo Resultados en: %AQUI%resultados
pause
exit /b

:ayuda
echo Arrastra una imagen GeoTIFF o una carpeta sobre delimitar.bat,
echo o ejecuta:  delimitar.bat foto.tif
echo.
"%PY%" "%AQUI%delimitar.py" --help
pause

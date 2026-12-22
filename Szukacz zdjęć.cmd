@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" goto run
echo Pierwsze uruchomienie: instaluje program. To potrwa kilka minut.
py -3.11 -m venv .venv || goto error
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -e . || goto error
:run
if not exist "models\siglip2\vision_model_fp16.onnx" ( ".venv\Scripts\python.exe" scripts\download_models.py || goto error )
set PYTHONPATH=%~dp0src
start "" ".venv\Scripts\pythonw.exe" -m szukacz
exit /b
:error
echo.
echo Nie udalo sie. Potrzebny jest Python 3.11 z python.org i polaczenie z internetem.
pause

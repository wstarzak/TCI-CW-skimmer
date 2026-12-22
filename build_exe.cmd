@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHON=.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
    echo Create the project virtual environment first. See README.md.
    exit /b 1
)
"%PYTHON%" -m PyInstaller --version >nul 2>&1
if errorlevel 1 (
    "%PYTHON%" -m pip install PyInstaller || exit /b 1
)
set "PYINSTALLER_CONFIG_DIR=%CD%\build\pyinstaller-cache"
"%PYTHON%" -m PyInstaller --onefile --console --noupx --name cwdecoder ^
    --specpath build --collect-all textual --copy-metadata textual ^
    cwdecoder_launcher.py || exit /b 1
"dist\cwdecoder.exe" --demo --once || exit /b 1
echo Built and tested "%CD%\dist\cwdecoder.exe"

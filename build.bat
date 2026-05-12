@echo off
setlocal
cd /d "%~dp0"

if not exist .venv (
    echo Creating venv...
    python -m venv .venv || goto :err
)

call .venv\Scripts\activate.bat || goto :err

python -m pip install --upgrade pip || goto :err
python -m pip install -r requirements.txt || goto :err
python -m pip install --upgrade pyinstaller || goto :err

pyinstaller --noconfirm --onefile --windowed --name PdfBuilder pdfbuilder.py || goto :err

echo.
echo === Built dist\PdfBuilder.exe ===
exit /b 0

:err
echo BUILD FAILED
exit /b 1

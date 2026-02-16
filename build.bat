@echo off
echo Building PhotoImporter...
call venv\Scripts\activate
pyinstaller --onefile --windowed --name "PhotoImporter" gui.py
echo.
if exist dist\PhotoImporter.exe (
    echo Build OK: dist\PhotoImporter.exe
) else (
    echo Build FAILED
)
pause

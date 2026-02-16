@echo off
echo ビルドを開始します...
call venv\Scripts\activate
pyinstaller --onefile --windowed --name "PhotoImporter" gui.py
echo.
if exist dist\PhotoImporter.exe (
    echo ビルド成功: dist\PhotoImporter.exe
) else (
    echo ビルド失敗
)
pause

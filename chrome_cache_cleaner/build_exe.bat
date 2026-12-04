@echo off
py -m pip install --upgrade pyinstaller
py -m PyInstaller --onefile --noconsole --name ChromeCacheCleaner chrome_cache_cleaner.py
pause

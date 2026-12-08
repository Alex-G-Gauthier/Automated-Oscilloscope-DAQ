@echo off
rem Builds InfiniiVision-DAQ on Windows. Needs Anaconda/Miniconda (or Python 3.10+ with tkinter).
rem Output:
rem   dist\InfiniiVision-DAQ-<version>-windows.zip   the folder app, ready to share or upload to GitHub
rem   dist\InfiniiVision-DAQ.lnk                      shortcut to the unpacked app on this PC
rem The build environment, temporary files and the unpacked app live in %LOCALAPPDATA% so cloud-synced
rem folders stay small.
setlocal
cd /d "%~dp0"
set "WORK=%LOCALAPPDATA%\InfiniiVision-DAQ-build"
set "APPDIR=%LOCALAPPDATA%\Programs\InfiniiVision-DAQ"
if not exist "%WORK%" mkdir "%WORK%"
echo ==== InfiniiVision-DAQ build %DATE% %TIME% ==== > build_log.txt
set "CONDA=%USERPROFILE%\anaconda3\Scripts\conda.exe"
if not exist "%CONDA%" set "CONDA=%USERPROFILE%\miniconda3\Scripts\conda.exe"
if exist "%CONDA%" (
    if not exist "%WORK%\env\python.exe" (
        echo Creating build environment ^(first time only, a few minutes^)...
        "%CONDA%" create -y -q -p "%WORK%\env" python=3.12 >> build_log.txt 2>&1
    )
    set "PY=%WORK%\env\python.exe"
) else (
    set "PY=python"
)
echo Installing packages...
"%PY%" -m pip install --upgrade pip >> build_log.txt 2>&1
"%PY%" -m pip install -r requirements.txt pyinstaller pytest >> build_log.txt 2>&1
echo Running tests...
"%PY%" -m pytest -q -p no:cacheprovider tests >> build_log.txt 2>&1
if errorlevel 1 (
    echo TESTS FAILED - see build_log.txt
    echo TESTS FAILED >> build_log.txt
    goto end
)
for /f "delims=" %%v in ('call "%PY%" -c "import infiniivision_daq as m; print(m.__version__)"') do set "VER=%%v"
echo Building version %VER%...
if exist "%WORK%\dist" rmdir /s /q "%WORK%\dist"
"%PY%" -m PyInstaller --noconfirm --clean --workpath "%WORK%\pyi_work" --distpath "%WORK%\dist" InfiniiVision-DAQ.spec >> build_log.txt 2>&1
if not exist "%WORK%\dist\InfiniiVision-DAQ\InfiniiVision-DAQ.exe" (
    echo BUILD FAILED - see build_log.txt
    echo BUILD FAILED >> build_log.txt
    goto end
)
if not exist dist mkdir dist
if exist dist\InfiniiVision-DAQ.exe del /q dist\InfiniiVision-DAQ.exe
set "ZIP=dist\InfiniiVision-DAQ-%VER%-windows.zip"
echo Packing %ZIP%...
powershell -NoProfile -Command "Compress-Archive -Path '%WORK%\dist\InfiniiVision-DAQ' -DestinationPath '%ZIP%' -Force" >> build_log.txt 2>&1
echo Installing to %APPDIR%...
if exist "%APPDIR%" rmdir /s /q "%APPDIR%"
xcopy /e /i /q /y "%WORK%\dist\InfiniiVision-DAQ" "%APPDIR%" >> build_log.txt 2>&1
rem a uniquely named copy of the icon makes Windows show the current icon instead of a cached old one
set "ICO=icon-%RANDOM%%RANDOM%.ico"
copy /y assets\icon.ico "%APPDIR%\%ICO%" >> build_log.txt 2>&1
if exist dist\InfiniiVision-DAQ.lnk del /q dist\InfiniiVision-DAQ.lnk
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%CD%\dist\InfiniiVision-DAQ.lnk'); $s.TargetPath='%APPDIR%\InfiniiVision-DAQ.exe'; $s.WorkingDirectory='%APPDIR%'; $s.IconLocation='%APPDIR%\%ICO%,0'; $s.Save()" >> build_log.txt 2>&1
rem refresh Windows' icon cache so the shortcut and taskbar show the current icon
ie4uinit.exe -ClearIconCache >> build_log.txt 2>&1
ie4uinit.exe -show >> build_log.txt 2>&1
echo BUILD OK: %ZIP%
echo Run it with dist\InfiniiVision-DAQ.lnk
echo BUILD OK >> build_log.txt
:end
pause

@echo off
rem Double-click to start Loophole Finder. The first run installs what it needs.
cd /d "%~dp0"
set "ENVDIR=%USERPROFILE%\.venvs\loophole-finder"
if exist "%ENVDIR%\ready.txt" goto run
echo Installing, this happens once...
py -3 -m venv "%ENVDIR%" || goto failed
"%ENVDIR%\Scripts\python.exe" -m pip install -q -r requirements.txt || goto failed
echo installed> "%ENVDIR%\ready.txt"
:run
"%ENVDIR%\Scripts\python.exe" -X utf8 -m loophole %*
if errorlevel 1 pause
exit /b
:failed
echo Could not install. Check that Python 3.11 or newer is installed from python.org and that you are online.
pause
exit /b 1

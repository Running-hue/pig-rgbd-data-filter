@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0.."

where py >nul 2>nul
if errorlevel 1 goto try_python
py -3 -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>nul
if not errorlevel 1 goto run_py

:try_python
where python >nul 2>nul
if errorlevel 1 goto missing_python
python -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>nul
if errorlevel 1 goto missing_python
python -X utf8 -B -u start.py %*
goto finished

:run_py
py -3 -X utf8 -B -u start.py %*
goto finished

:missing_python
echo Python 3.9 or newer was not found.
echo Install Python for Windows and enable "Add python.exe to PATH".
pause
exit /b 1

:finished
set "review_exit_code=%errorlevel%"
if "%review_exit_code%"=="0" exit /b 0
echo.
echo The application stopped with an error. See the message above.
pause
exit /b %review_exit_code%

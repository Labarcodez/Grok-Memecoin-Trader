@echo off
rem ============================================================================================
rem  NIGHT SNIPER // SWARM - live PAPER desk for Windows.
rem  PAPER MONEY ONLY: this project has no wallet, no private key and no order endpoint.
rem  Double-click to start. It sets itself up the first time, then runs the loop and the dashboard.
rem  Files live in %USERPROFILE%\NightSniper-Swarm  (delete that folder to remove everything).
rem  To stop: close this window (or press Ctrl+C, then Y) and close the minimized "dashboard server" window.
rem ============================================================================================
title NIGHT SNIPER swarm - PAPER
set "PYTHONUTF8=1"
set "ROOT=%USERPROFILE%\NightSniper-Swarm"
set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not exist "%PY%" set "PY=python"

if exist "%ROOT%\swarm\cli.py" goto have_code
where git >nul 2>nul
if errorlevel 1 goto no_git
echo Cloning the repository into %ROOT% ...
git clone https://github.com/Labarcodez/Grok-Memecoin-Trader "%ROOT%"
if errorlevel 1 goto fail
goto have_code

:no_git
echo Git was not found, so the code is downloaded as a zip instead.
mkdir "%ROOT%" 2>nul
curl.exe -L -o "%TEMP%\nightsniper.zip" https://github.com/Labarcodez/Grok-Memecoin-Trader/archive/refs/heads/main.zip
if errorlevel 1 goto fail
tar -xf "%TEMP%\nightsniper.zip" -C "%TEMP%"
if errorlevel 1 goto fail
xcopy /E /I /Y "%TEMP%\Grok-Memecoin-Trader-main\*" "%ROOT%\" >nul
if errorlevel 1 goto fail
goto have_code

:have_code
cd /d "%ROOT%"
if exist ".git" git pull --ff-only
if exist ".venv\Scripts\python.exe" goto have_venv
echo Creating the Python environment (first run only) ...
"%PY%" -m venv .venv
if errorlevel 1 goto fail

:have_venv
set "VPY=%ROOT%\.venv\Scripts\python.exe"
echo Installing or checking the Python packages ...
"%VPY%" -m pip install --quiet --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto fail
echo.
echo Checking the desk and the live feeds ...
"%VPY%" -m swarm.cli doctor
echo.
start "dashboard server" /min "%VPY%" -m http.server 8000 --bind 127.0.0.1
timeout /t 3 /nobreak >nul
start "" http://127.0.0.1:8000/index.html

:loop
echo [%date% %time%] PAPER loop starting. Dashboard: http://127.0.0.1:8000/index.html
"%VPY%" -m swarm.cli run --interval 15 --data data --verbose
echo The loop exited with code %errorlevel%. Restarting in 15 seconds (it resumes from its checkpoint).
timeout /t 15 /nobreak >nul
goto loop

:fail
echo.
echo Something failed above. Nothing was traded: this project cannot place real orders.
pause
exit /b 1

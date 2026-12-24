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
git clone https://github.com/Labarcodez/Memecoin-SNIPER-SWARM "%ROOT%"
if errorlevel 1 goto fail
goto have_code

:no_git
echo Git was not found, so the code is downloaded as a zip instead.
mkdir "%ROOT%" 2>nul
curl.exe -L -o "%TEMP%\nightsniper.zip" https://github.com/Labarcodez/Memecoin-SNIPER-SWARM/archive/refs/heads/main.zip
if errorlevel 1 goto fail
tar -xf "%TEMP%\nightsniper.zip" -C "%TEMP%"
if errorlevel 1 goto fail
xcopy /E /I /Y "%TEMP%\Memecoin-SNIPER-SWARM-main\*" "%ROOT%\" >nul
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
rem Optional on-chain data feed: a local helius.env (one line, HELIUS_API_KEY=...) next to this file or in the project folder.
rem It is read into this window's environment only, never committed (.gitignore) and never printed or written to any state file.
for %%F in ("%~dp0helius.env" "%ROOT%\helius.env") do if exist %%F for /f "usebackq eol=# tokens=1,* delims==" %%A in (%%F) do set "%%A=%%B"
if defined HELIUS_API_KEY (echo Helius on-chain feed: key found, using it) else (echo Helius on-chain feed: no key found, using the slower public feeds)
echo.
echo Checking the desk and the live feeds ...
"%VPY%" -m swarm.cli doctor
echo.
rem output goes nowhere on purpose: a click in a printing window pauses it, which froze the dashboard
start "dashboard server" /min cmd /c ""%VPY%" -m http.server 8000 --bind 127.0.0.1 >nul 2>&1"
timeout /t 3 /nobreak >nul
start "" http://127.0.0.1:8000/index.html

:loop
echo [%date% %time%] PAPER loop starting. Dashboard: http://127.0.0.1:8000/index.html
"%VPY%" -m swarm.cli run --data data --verbose
echo The loop exited with code %errorlevel%. Restarting in 15 seconds (it resumes from its checkpoint).
timeout /t 15 /nobreak >nul
goto loop

:fail
echo.
echo Something failed above. Nothing was traded: this project cannot place real orders.
pause
exit /b 1

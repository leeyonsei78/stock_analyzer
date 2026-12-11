@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

rem ==============================================================
rem  stock_analyzer : one-click local LLM replay (Arm 1-L)
rem
rem  Runs the whole local replay in one go (scheduled weekly, Sat 07:00):
rem    [1/3] git pull --rebase        get the newest Arm 1 snapshots
rem    [2/3] Arm 1-L, news included   --json-schema
rem    [3/3] Arm 1-L, news excluded   --json-schema --no-news
rem
rem  --json-schema forces the output shape (market_view + exactly 5 picks)
rem  on the server side; the system/user prompts are unchanged. If the
rem  server rejects json_schema, the script retries with json_object and
rem  records that fallback in response_format_mode.
rem
rem  Usage
rem    run_local_all.bat             double-click in Explorer
rem    run_local_all.bat --nopause   for Windows Task Scheduler
rem
rem  Exit code
rem    0 = both arms finished cleanly
rem    3 = both arms saved their log but the git push failed
rem    1 = a run failed
rem    2 = setup/usage error
rem
rem  The messages in this file are ASCII on purpose. The Korean
rem  output comes from the Python scripts, and "chcp 65001" keeps
rem  that UTF-8 text readable in the console.
rem ==============================================================

set "PAUSE_AT_END=1"
if /I "%~1"=="--nopause" set "PAUSE_AT_END=0"

set "MODEL=qwen2.5:14b"
set "RC_NEWS=-"
set "RC_NONEWS=-"

echo ================================================================
echo  stock_analyzer  =  local LLM replay  /  Arm 1-L
echo  repo  : %CD%
echo  model : %MODEL%
echo  start : %DATE% %TIME%
echo ================================================================
echo.

rem ---------------- [0/3] Python interpreter ----------------
python --version >nul 2>&1
if errorlevel 1 goto :try_py_launcher
set "PY=python"
goto :py_ready

:try_py_launcher
py -3 --version >nul 2>&1
if errorlevel 1 goto :no_python
set "PY=py -3"

:py_ready
echo [0/3] Python : %PY%
echo.

rem ---------------- [1/3] git pull --rebase ----------------
echo [1/3] git pull --rebase
echo ----------------------------------------------------------------
git pull --rebase
if errorlevel 1 goto :git_failed
echo ----------------------------------------------------------------
echo [1/3] OK
echo.

rem ---------------- [2/3] Arm 1-L : news included ----------------
echo [2/3] Arm 1-L : news included  /  --json-schema
echo ----------------------------------------------------------------
%PY% research\run_local_replay.py --model %MODEL% --json-schema --git-push
set "RC_NEWS=%ERRORLEVEL%"
echo ----------------------------------------------------------------
call :show_rc "2/3 news-included" "%RC_NEWS%"
if "%RC_NEWS%"=="2" goto :abort_usage
echo.

rem ---------------- [3/3] Arm 1-L : news excluded ----------------
echo [3/3] Arm 1-L : news excluded  /  --json-schema --no-news
echo ----------------------------------------------------------------
%PY% research\run_local_replay.py --model %MODEL% --json-schema --no-news --git-push
set "RC_NONEWS=%ERRORLEVEL%"
echo ----------------------------------------------------------------
call :show_rc "3/3 news-excluded" "%RC_NONEWS%"
echo.

goto :summary

rem ==============================================================
rem  Subroutine: readable verdict for one replay exit code
rem    %1 = step label, %2 = exit code
rem ==============================================================
:show_rc
if "%~2"=="0" (
    echo   %~1 : OK
    goto :eof
)
if "%~2"=="3" (
    echo   %~1 : log SAVED but git push FAILED - records are safe, push later.
    goto :eof
)
if "%~2"=="2" (
    echo   %~1 : SETUP/USAGE ERROR - check the model and the paths above.
    goto :eof
)
if "%~2"=="1" (
    echo   %~1 : RUN FAILED - is Ollama running?  see: ollama list
    goto :eof
)
echo   %~1 : unexpected exit code %~2
goto :eof

rem ==============================================================
rem  Summary
rem ==============================================================
:summary
set "EXITCODE=0"
if not "%RC_NEWS%"=="0" set "EXITCODE=1"
if not "%RC_NONEWS%"=="0" set "EXITCODE=1"
rem if the only problem on both arms was the push, keep the script's own "3"
if "%RC_NEWS%"=="3" if "%RC_NONEWS%"=="3" set "EXITCODE=3"

echo ================================================================
echo  SUMMARY
echo ----------------------------------------------------------------
echo   [1/3] git pull --rebase   : OK
echo   [2/3] news included       : exit %RC_NEWS%
echo   [3/3] news excluded       : exit %RC_NONEWS%
echo ----------------------------------------------------------------
echo   log    : research\data\local_llm_log.jsonl
echo   end    : %DATE% %TIME%
echo   result : %EXITCODE%   0 ok / 3 push failed only / 1 run failed
echo ================================================================
echo.
goto :finish

rem ==============================================================
rem  Error handling
rem ==============================================================
:no_python
echo.
echo [ERROR] Python was not found. Tried both "python" and the "py" launcher.
echo         Install Python 3.9 or newer from https://www.python.org/downloads/
echo         and tick "Add python.exe to PATH" during setup, then run this again.
goto :fail

:git_failed
echo.
echo [ERROR] Step 1/3 "git pull --rebase" failed.
echo         The local copy may be behind, or it holds local changes that block
echo         the rebase, so the newest Arm 1 snapshots would be missing.
echo         Inspect and fix it with:
echo             git -C "%CD%" status
echo             git -C "%CD%" pull --rebase
echo         then run this file again. Nothing was sent to the model.
goto :fail

:abort_usage
echo.
echo [ERROR] Step 2/3 stopped with a setup/usage error - exit 2 - so step 3/3
echo         was skipped. Usual causes:
echo           - Ollama is not running          : start it, or run "ollama serve"
echo           - model "%MODEL%" not installed  : ollama pull %MODEL%
echo           - not enough context for it      : retry with a smaller model
echo             %PY% research\run_local_replay.py --model qwen2.5:7b --json-schema
echo         See the messages above for the exact reason.
goto :fail

:fail
echo.
echo ================================================================
echo  ABORTED - read the error above.
echo ================================================================
if "%PAUSE_AT_END%"=="1" pause
endlocal
exit /b 1

:finish
if "%PAUSE_AT_END%"=="1" pause
endlocal
exit /b %EXITCODE%

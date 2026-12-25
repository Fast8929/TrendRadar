@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
where py >nul 2>&1
if not errorlevel 1 (
  py -3 -I deploy_morning.py
) else (
  where python >nul 2>&1
  if not errorlevel 1 (
    python -I deploy_morning.py
  ) else (
    where uv >nul 2>&1
    if not errorlevel 1 (
      uv run --no-project --python 3.12 python -I deploy_morning.py
    ) else (
      echo Please install Python 3.12 or uv, then run again.
    )
  )
)
pause

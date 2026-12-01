@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"

echo Setting up Quantum-AI Hybrid Defense Dashboard Environment...

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python is not installed or not in PATH. Please install Python 3.10+ and retry.
    pause
    exit /b 1
)

if not exist "quantum_env\Scripts\python.exe" (
    echo Creating virtual environment in quantum_env...
    python -m venv quantum_env
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
) else (
    echo Using existing virtual environment: quantum_env
)

echo Installing pinned dependencies...
quantum_env\Scripts\python.exe -m pip install -r requirements.txt
if not errorlevel 1 goto :setup_done

echo.
echo [WARN] Standard pip install failed ^(often due to the Windows 260-character path limit^).
echo Retrying installation using a temporary drive mapping...

set "DRIVE_LETTER="
for %%D in (Z Y X W V U T S R Q P O N M L K J I H G F E D) do (
    if not exist "%%D:\" (
        set "DRIVE_LETTER=%%D"
        goto :found_drive
    )
)

echo [ERROR] No free drive letter available for temporary mapping.
echo Please enable Windows Long Paths or move this folder closer to C:\ and retry.
pause
exit /b 1

:found_drive
subst !DRIVE_LETTER!: "%CD%"
if errorlevel 1 (
    echo [ERROR] Failed to map temporary drive !DRIVE_LETTER!:.
    pause
    exit /b 1
)

!DRIVE_LETTER!:\quantum_env\Scripts\python.exe -m pip install -r !DRIVE_LETTER!:\requirements.txt
set "PIP_EXIT=!ERRORLEVEL!"
subst !DRIVE_LETTER!: /d

if not "!PIP_EXIT!"=="0" (
    echo [ERROR] Dependency installation failed.
    pause
    exit /b !PIP_EXIT!
)

:setup_done
echo.
echo Setup Complete! To run the app:
echo   quantum_env\Scripts\activate
echo   python -m streamlit run app.py
echo.
echo Default Login - Username: admin  Password: quantum_secure
pause

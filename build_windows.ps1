param(
    [switch]$Installer
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $projectRoot 'quantum_env\Scripts\python.exe'

if (-not (Test-Path -LiteralPath $python)) {
    throw "Create the project environment first: python -m venv quantum_env"
}

Push-Location $projectRoot
try {
    & $python -m pip install -r requirements.txt -r requirements-desktop.txt

    # The server keeps a console-capable process for Streamlit logging, but the
    # launcher starts it without a visible console window.
    & $python -m PyInstaller --noconfirm --clean --onefile --console `
        --name quantum_dashboard_server `
        --add-data "app.py;." `
        --add-data "passwords.txt;." `
        --collect-all streamlit `
        --hidden-import cryptography.fernet `
        --hidden-import serial.tools.list_ports `
        --hidden-import pandas `
        --hidden-import plotly.graph_objects `
        --hidden-import plotly.express `
        desktop_server.py

    & $python -m PyInstaller --noconfirm --clean --onedir --windowed `
        --name QuantumAIDefenseDashboard `
        --add-binary "dist\quantum_dashboard_server.exe;." `
        --hidden-import clr `
        --collect-all webview `
        desktop_launcher.py

    if ($Installer) {
        $isccPath = (Get-Command ISCC.exe -ErrorAction SilentlyContinue).Path
        if (-not $isccPath) {
            $knownCompilerPaths = @(
                (Join-Path $env:ProgramFiles 'Inno Setup 7\ISCC.exe'),
                (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 7\ISCC.exe'),
                (Join-Path $env:ProgramFiles 'Inno Setup 6\ISCC.exe'),
                (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe')
            )
            $isccPath = $knownCompilerPaths | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
        }
        if (-not $isccPath) {
            throw "Inno Setup is required for -Installer. Install it from https://jrsoftware.org/isdl.php and run this command again."
        }
        & $isccPath installer\QuantumAIDefenseDashboard.iss
    }
}
finally {
    Pop-Location
}

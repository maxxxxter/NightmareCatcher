# Baut die Server-EXE (dist\NightmareCatcher-Server.exe) mit dem App-Icon.
#
# Lokal:  einmalig `python -m venv .venv` und `.venv\Scripts\pip install -r requirements.txt`,
#         dann `.\build_exe.ps1`.
# CI:     `.\build_exe.ps1 -Python python` (nutzt die vorhandene Python-Umgebung).
#
# --windowed: kein Konsolenfenster - der Server lebt im Tray-Symbol,
# Logausgaben landen in nightmarecatcher-server.log neben der EXE.
# Dieselbe EXE läuft auch als Windows-Dienst (`service install`, P16; braucht pywin32
# aus requirements.txt). Im Dienst liegen Daten und Log unter %ProgramData%\NightmareCatcher.
#
# Eigenes Fenster (P15): pywebview (+ pythonnet) kommt aus requirements.txt mit in die EXE.
# Dieselbe EXE startet mit --window den Fenster-Prozess (siehe nc/desktop/launcher.py).
# Die Hooks für webview und clr liefert pyinstaller-hooks-contrib.
param(
    [string]$Python = ""
)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not $Python) {
    if (Test-Path ".venv\Scripts\python.exe") { $Python = ".venv\Scripts\python.exe" } else { $Python = "python" }
}
$Icon = Join-Path $PSScriptRoot "..\assets\icon\nightmarecatcher.ico"
$TrayPng = Join-Path $PSScriptRoot "..\assets\icon\png\nightmarecatcher-64.png"

& $Python -m pip install --disable-pip-version-check -q pyinstaller
if ($LASTEXITCODE -ne 0) { throw "pip install pyinstaller fehlgeschlagen" }

& $Python -m PyInstaller --noconfirm --clean --onefile --windowed --name NightmareCatcher-Server `
    --icon "$Icon" `
    --add-data "static;static" `
    --add-data "${TrayPng};assets" `
    --paths ..\common `
    --collect-submodules nc `
    --collect-submodules ncommon `
    --collect-submodules uvicorn `
    --collect-submodules pystray `
    --hidden-import win32timezone `
    --hidden-import servicemanager `
    --hidden-import win32serviceutil `
    --hidden-import win32service `
    --hidden-import win32event `
    --hidden-import webview `
    --hidden-import webview.platforms.winforms `
    --hidden-import clr `
    --collect-submodules zeroconf `
    run.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller (Server) fehlgeschlagen" }
Write-Host "Fertig: dist\NightmareCatcher-Server.exe"

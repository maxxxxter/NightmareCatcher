# Baut die Agent-EXE (dist\NightmareCatcher-Agent.exe) mit dem App-Icon.
#
# Lokal:  einmalig `python -m venv .venv` und `.venv\Scripts\pip install -r requirements.txt`,
#         dann `.\build_exe.ps1`.
# CI:     `.\build_exe.ps1 -Python python` (nutzt die vorhandene Python-Umgebung).
#
# ..\common steht im Suchpfad, damit der Agent `ncommon` nutzen kann (Umstieg in P1).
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
$WinPng32 = Join-Path $PSScriptRoot "..\assets\icon\png\nightmarecatcher-32.png"
$WinPng16 = Join-Path $PSScriptRoot "..\assets\icon\png\nightmarecatcher-16.png"

& $Python -m pip install --disable-pip-version-check -q pyinstaller
if ($LASTEXITCODE -ne 0) { throw "pip install pyinstaller fehlgeschlagen" }

& $Python -m PyInstaller --noconfirm --clean --onefile --windowed --name NightmareCatcher-Agent `
    --icon "$Icon" `
    --add-data "${TrayPng};assets" `
    --add-data "${WinPng32};assets" `
    --add-data "${WinPng16};assets" `
    --paths ..\common `
    --collect-submodules ncommon `
    --collect-submodules pystray `
    --collect-submodules zeroconf `
    agent_gui.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller (Agent) fehlgeschlagen" }
Write-Host "Fertig: dist\NightmareCatcher-Agent.exe"

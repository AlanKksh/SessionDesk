# Builds dist\SessionDesk-Servidor.exe: the SessionDesk server for the notebook.
# Double-click it on the notebook and choose "1. Instalar".
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root

if (-not (Test-Path "$root\assets\icon.ico")) { python "$root\scripts\make_icon.py" --from-png }

python -m PyInstaller --noconfirm --onefile --console --name SessionDesk-Servidor `
    --distpath "$root\build\out" `
    --workpath "$root\build\server" `
    --specpath "$root\build" `
    --icon "$root\assets\icon.ico" `
    --paths "$root\relay" `
    --hidden-import cryptography `
    "$root\relay\server_windows.py"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller falhou" }

New-Item -ItemType Directory -Force "$root\dist" | Out-Null
try {
    Move-Item -Force "$root\build\out\SessionDesk-Servidor.exe" "$root\dist\SessionDesk-Servidor.exe"
} catch {
    throw "Feche o SessionDesk-Servidor.exe que esta aberto a partir da pasta dist e rode de novo."
}
Write-Host ""
Write-Host "Pronto: $root\dist\SessionDesk-Servidor.exe"

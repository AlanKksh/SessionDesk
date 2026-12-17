# Builds dist\SessionDesk.exe: ONE file that installs itself (per Windows user,
# no admin) with a desktop icon on the first double-click.
# Your own icon: replace assets\icon.png (square PNG) before building.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root

& "$root\scripts\build_web.ps1"
python "$root\scripts\make_icon.py" --from-png
python "$root\scripts\make_version_file.py"

# Build into build\out first and only then replace dist\SessionDesk.exe in one step,
# so nobody can start a half-written exe (that corrupts the install).
python -m PyInstaller --noconfirm --onefile --windowed --name SessionDesk `
    --distpath "$root\build\out" `
    --icon "$root\assets\icon.ico" `
    --version-file "$root\build\version_info.txt" `
    --paths "$root\src" `
    --add-data "$root\web\dist;web\dist" `
    --add-data "$root\assets;assets" `
    --collect-submodules uvicorn `
    --hidden-import webview.platforms.edgechromium `
    --hidden-import webview.platforms.winforms `
    --hidden-import pystray._win32 `
    "$root\run.py"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller falhou" }

New-Item -ItemType Directory -Force "$root\dist" | Out-Null
try {
    Move-Item -Force "$root\build\out\SessionDesk.exe" "$root\dist\SessionDesk.exe"
} catch {
    throw "Feche o SessionDesk.exe que esta aberto a partir da pasta dist e rode de novo."
}

Write-Host ""
Write-Host "Pronto: $root\dist\SessionDesk.exe"
Write-Host "Copie para cada usuario do Windows e de dois cliques: ele se instala e cria o icone."

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Copy-Item "$root\assets\icon.png" "$root\web\public\app-icon.png" -Force
Set-Location "$root\web"
if (-not (Test-Path "node_modules")) {
    npm install
}
npm run build
Set-Location $root
python -m pip install -r requirements.txt
Write-Host "Web build ready. Run: python run.py"

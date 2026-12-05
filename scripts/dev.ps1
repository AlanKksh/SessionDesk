$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$env:SESSIONDESK_OPEN_BROWSER = "0"
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$root'; python run.py"
Set-Location "$root\web"
if (-not (Test-Path "node_modules")) {
    npm install
}
npm run dev
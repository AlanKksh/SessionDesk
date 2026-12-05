$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root
python -m pip install -r requirements.txt
Write-Host "Dependencies installed. Run: python run.py"
# Publica uma versão nova do SessionDesk com UM comando:
#   1. aumente __version__ em src\sessiondesk\__init__.py (ex.: 0.4.6 -> 0.4.7)
#   2. rode:  scripts\publicar.ps1
# Ele gera o .exe, assina com secrets\release_private.key e envia para a Release do
# GitHub (UPDATE_REPO em src\sessiondesk\server_config.py). Os programas instalados
# mostram o aviso com o botão "Atualizar".
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root

& "$root\scripts\build_exe.ps1"
python "$root\scripts\release.py"
if ($LASTEXITCODE -ne 0) { throw "Falha ao assinar a versão" }
python "$root\scripts\publish_github.py"
if ($LASTEXITCODE -ne 0) { throw "Falha ao publicar no GitHub" }

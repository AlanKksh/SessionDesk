"""Cria no servidor as contas listadas em secrets/contas-usuarios/*.txt (pessoas)
e secrets/contas-notebook/*.txt (contas fixas dos usuários do Windows do notebook).

Uso (com o SessionDesk aberto e logado com a conta de administrador):
    python scripts/criar_contas.py

Cada arquivo .txt precisa ter as linhas:
    Nome: João Henrique
    Usuário: joao.henrique
    Senha inicial: Inicial123456
    Conta fixa:    sim        (opcional; senha nunca muda e pode ficar vazia)

Contas que já existem são ignoradas. A pessoa troca a senha no primeiro login.
Nenhuma senha fica neste script: tudo é lido da pasta secrets/ (fora do git).
"""
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

root = Path(__file__).resolve().parents[1]
pastas = [root / "secrets" / "contas-usuarios", root / "secrets" / "contas-notebook"]


def ler_conta(arq: Path) -> dict:
    campos = {}
    for linha in arq.read_text(encoding="utf-8").splitlines():
        if ":" in linha:
            k, v = linha.split(":", 1)
            campos[k.strip().lower()] = v.strip()
    return {
        "name": campos.get("nome", ""),
        "user": campos.get("usuário") or campos.get("usuario", ""),
        "password": campos.get("senha inicial", ""),
        "fixed": campos.get("conta fixa", "").lower() in ("sim", "s", "yes"),
    }


def main() -> None:
    cfg_file = Path(os.environ.get("LOCALAPPDATA", "")) / "SessionDesk" / "config.json"
    if not cfg_file.exists():
        sys.exit(f"ERRO: não achei {cfg_file}. Instale e abra o SessionDesk neste usuário.")
    cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
    port, token = cfg.get("ui_port"), cfg.get("ui_token")
    if not port or not token:
        sys.exit("ERRO: abra o SessionDesk antes de rodar este script.")
    base = f"http://127.0.0.1:{port}"
    cookie = f"sd_token_{port}={token}"

    def chamar(payload: dict) -> dict:
        req = urllib.request.Request(
            base + "/api/admin", data=json.dumps(payload).encode(), method="POST",
            headers={"Content-Type": "application/json", "Cookie": cookie},
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            detalhe = e.read().decode("utf-8", "replace")
            try:
                detalhe = json.loads(detalhe).get("detail", detalhe)
            except ValueError:
                pass
            raise RuntimeError(detalhe) from None
        except urllib.error.URLError:
            sys.exit("ERRO: o SessionDesk não está aberto (não respondeu).")

    try:
        existentes = {u["user"] for u in chamar({"action": "list"}).get("users", [])}
    except RuntimeError as e:
        sys.exit(f"ERRO: {e} (entre no SessionDesk com a conta de administrador).")

    arquivos = [a for p in pastas if p.exists() for a in sorted(p.glob("*.txt"))]
    if not arquivos:
        sys.exit("Nenhum arquivo em secrets/contas-usuarios nem em secrets/contas-notebook.")
    for arq in arquivos:
        c = ler_conta(arq)
        if not c["user"] or (not c["password"] and not c["fixed"]):
            print(f"  {arq.name}: ignorado (faltam 'Usuário:' ou 'Senha inicial:')")
            continue
        if c["user"] in existentes:
            print(f"  {c['user']}: já existe")
            continue
        try:
            chamar({"action": "create", **c, "admin": False})
            print(f"  {c['user']}: criado ({c['name']}{', conta fixa' if c['fixed'] else ''})")
        except RuntimeError as e:
            print(f"  {c['user']}: ERRO {e}")


if __name__ == "__main__":
    main()

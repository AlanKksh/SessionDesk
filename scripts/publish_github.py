"""Publishes dist/update (signed by scripts/release.py) as a GitHub release of
server_config.UPDATE_REPO, so every installed SessionDesk shows the "Atualizar" button.

Needs a GitHub token in secrets/github_token.txt (never committed: secrets/ is in
.gitignore). Create it at https://github.com/settings/personal-access-tokens/new
-> "Only select repositories": the releases repo -> Permissions: Contents = Read and write.
"""
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "src"))
from sessiondesk import server_config  # noqa: E402

API = "https://api.github.com"


def fail(msg: str) -> None:
    print("ERRO:", msg)
    sys.exit(1)


def call(method: str, url: str, token: str, data: bytes | None = None, ctype: str = "application/json") -> dict:
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "SessionDesk-Publisher",
            "Content-Type": ctype,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            body = r.read()
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        if e.code == 401:
            fail("Token do GitHub inválido ou vencido (secrets/github_token.txt).")
        if e.code == 404:
            fail(f"Repositório '{server_config.UPDATE_REPO}' não encontrado ou o token não tem acesso a ele.")
        if e.code == 422 and "already_exists" in detail:
            fail("Esta versão já foi publicada. Aumente __version__ em src/sessiondesk/__init__.py.")
        fail(f"GitHub respondeu {e.code}: {detail}")


def main() -> None:
    repo = getattr(server_config, "UPDATE_REPO", "")
    if not repo:
        fail("Defina UPDATE_REPO em src/sessiondesk/server_config.py (ex.: 'seu-usuario/sessiondesk-releases').")
    token_file = root / "secrets" / "github_token.txt"
    if not token_file.exists():
        fail(f"Crie {token_file} com um token do GitHub (veja o topo deste script).")
    token = token_file.read_text(encoding="utf-8").strip()
    update = root / "dist" / "update"
    info = json.loads((update / "version.json").read_text(encoding="utf-8"))
    version = info["version"]

    print(f"Publicando a versão {version} em github.com/{repo} ...")
    rel = call(
        "POST",
        f"{API}/repos/{repo}/releases",
        token,
        json.dumps(
            {
                "tag_name": f"v{version}",
                "name": f"SessionDesk {version}",
                "body": "SessionDesk.exe: dê dois cliques em cada usuário do Windows para instalar. "
                "Quem já tem o programa vê o aviso com o botão Atualizar.",
            }
        ).encode(),
    )
    # The Chrome download scanner blocks a bare .exe as "dangerous"; the same file inside
    # a .zip downloads normally. People install from the .zip; the updater keeps using the
    # raw SessionDesk.exe. (A .zip does not remove the SmartScreen "unknown publisher"
    # warning on first run — that needs a code-signing certificate.)
    import zipfile

    zip_path = update / "SessionDesk.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(update / "SessionDesk.exe", "SessionDesk.exe")

    upload = rel["upload_url"].split("{")[0]
    files = [
        (update / "version.json", "application/json"),
        (update / "SessionDesk.exe", "application/octet-stream"),
        (zip_path, "application/zip"),
    ]
    # SessionDesk-Servidor.exe is NEVER published here: this repo is public, and the
    # server stays only with the administrator (dist/ or the private repo).
    for path, ctype in files:
        name = path.name
        data = path.read_bytes()
        print(f"  enviando {name} ({len(data) // 1024} KB)...")
        call("POST", f"{upload}?name={name}", token, data, ctype)
    print(f"Pronto! {rel.get('html_url', '')}")
    print("Os programas instalados vão mostrar o aviso com o botão Atualizar (em até 10 minutos, ou ao abrir).")


if __name__ == "__main__":
    main()

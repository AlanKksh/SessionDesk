"""Server built into the program you distribute.

Fill these in BEFORE building the exe you send to your people (scripts\\build_exe.ps1):
then nobody needs to type the server address, and the program only trusts YOUR
server (fingerprint printed by `python3 relay_server.py --fingerprint`).
Leave empty to let each person type the address (the first server contacted is
then remembered and pinned).
"""
DEFAULT_RELAY = "100.126.127.3:21116"  # notebook (Tailscale)
DEFAULT_FINGERPRINT = "3f97da009d2b427a4588b3571442b119a5b7f36938e45dcdbf5955723761dd29"

# PUBLIC GitHub repository that holds ONLY the released .exe files (not the code),
# e.g. "seu-usuario/sessiondesk-releases". The program checks its latest release when
# it opens and every hour, and shows the "Atualizar" button. Publish with
# scripts/publicar.ps1. Every release must be signed with secrets/release_private.key.
UPDATE_REPO = "AlanKksh/sessiondesk-releases"

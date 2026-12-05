"""Server built into the program you distribute.

Fill these in BEFORE building the exe you send to your people (scripts\\build_exe.ps1):
then nobody needs to type the server address, and the program only trusts YOUR
server (fingerprint printed by `python3 relay_server.py --fingerprint`).
Leave empty to let each person type the address (the first server contacted is
then remembered and pinned).
"""
DEFAULT_RELAY = ""  # ex.: "123.45.67.89:21116"
DEFAULT_FINGERPRINT = ""  # ex.: "3f1c...e9" (64 hex characters)

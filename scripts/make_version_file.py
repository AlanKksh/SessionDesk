"""Writes build/version_info.txt: Windows version metadata for SessionDesk.exe.

An exe with a real product name, company and version looks far less suspicious to
antivirus (fewer false positives) than a blank PyInstaller build. It does NOT replace
code signing: the SmartScreen "unknown publisher" warning needs a certificate.
"""
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "src"))
from sessiondesk import __version__  # noqa: E402

parts = (__version__.split(".") + ["0", "0", "0", "0"])[:4]
nums = ", ".join(str(int("".join(c for c in p if c.isdigit()) or 0)) for p in parts)

TEMPLATE = f"""\
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=({nums}),
    prodvers=({nums}),
    mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0),
  ),
  kids=[
    StringFileInfo([
      StringTable('040904B0', [
        StringStruct('CompanyName', 'SessionDesk'),
        StringStruct('FileDescription', 'SessionDesk - acesso remoto'),
        StringStruct('FileVersion', '{__version__}'),
        StringStruct('InternalName', 'SessionDesk'),
        StringStruct('OriginalFilename', 'SessionDesk.exe'),
        StringStruct('ProductName', 'SessionDesk'),
        StringStruct('ProductVersion', '{__version__}'),
      ]),
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])]),
  ],
)
"""

out = root / "build" / "version_info.txt"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(TEMPLATE, encoding="utf-8")
print(f"version_info.txt: {__version__} -> ({nums})")

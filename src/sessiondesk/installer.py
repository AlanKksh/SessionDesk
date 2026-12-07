"""Self-install like AnyDesk: the single SessionDesk.exe copies itself into the
current Windows user's folder and creates the desktop / Start menu icons.

Per user, no administrator needed: each Windows user installs their own copy,
with their own ID, port and password.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

APP_NAME = "SessionDesk"
_UNINSTALL_KEY = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_NAME}"
_NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW


def install_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Programs" / APP_NAME


def installed_exe() -> Path:
    return install_dir() / f"{APP_NAME}.exe"


def _desktop_dir() -> Path:
    try:
        import ctypes
        from ctypes import wintypes

        buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, buf)  # CSIDL_DESKTOPDIRECTORY
        if buf.value:
            return Path(buf.value)
    except Exception:
        pass
    return Path.home() / "Desktop"


def _start_menu_dir() -> Path:
    return Path(os.environ.get("APPDATA") or Path.home()) / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def shortcut_paths() -> list[Path]:
    return [_desktop_dir() / f"{APP_NAME}.lnk", _start_menu_dir() / f"{APP_NAME}.lnk"]


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def running_from_install_dir() -> bool:
    if not is_frozen():
        return True  # dev mode (python run.py): never self-install
    try:
        return Path(sys.executable).resolve().parent == install_dir().resolve()
    except OSError:
        return False


def _sha256(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _create_shortcut(lnk: Path, target: Path, icon: Path) -> None:
    lnk.parent.mkdir(parents=True, exist_ok=True)
    script = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut(" + _ps_quote(str(lnk)) + ");"
        "$s.TargetPath=" + _ps_quote(str(target)) + ";"
        "$s.WorkingDirectory=" + _ps_quote(str(target.parent)) + ";"
        "$s.IconLocation=" + _ps_quote(f"{icon},0") + ";"
        "$s.Description='SessionDesk - acesso remoto';$s.Save()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        check=True,
        creationflags=_NO_WINDOW,
        timeout=30,
    )


def _write_uninstall_entry(exe: Path) -> None:
    import winreg

    from sessiondesk import __version__

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _UNINSTALL_KEY) as k:
        winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
        winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, __version__)
        winreg.SetValueEx(k, "Publisher", 0, winreg.REG_SZ, APP_NAME)
        winreg.SetValueEx(k, "DisplayIcon", 0, winreg.REG_SZ, str(exe))
        winreg.SetValueEx(k, "InstallLocation", 0, winreg.REG_SZ, str(exe.parent))
        winreg.SetValueEx(k, "UninstallString", 0, winreg.REG_SZ, f'"{exe}" --uninstall')
        winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)


def _close_running(*exes: Path) -> None:
    """Ends this Windows user's processes of the replaced old version. Windows keeps
    reporting a renamed exe under its original path, so both paths are checked.
    The installer itself runs from elsewhere (e.g. Downloads) and is never matched."""
    paths = ",".join(_ps_quote(str(e)) for e in exes)
    script = (
        f"$p=@({paths}); Get-Process -ErrorAction SilentlyContinue | "
        "Where-Object { $p -contains $_.Path } | Stop-Process -Force"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            creationflags=_NO_WINDOW,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def installed_version() -> str:
    """Version recorded by the last install/update (Apps list entry)."""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _UNINSTALL_KEY) as k:
            return str(winreg.QueryValueEx(k, "DisplayVersion")[0])
    except OSError:
        return ""


def install() -> Path:
    """Copy this exe to the user's install dir (overwriting = update) and create icons."""
    target = installed_exe()
    target.parent.mkdir(parents=True, exist_ok=True)
    src = Path(sys.executable).resolve()
    from sessiondesk import __version__
    from sessiondesk.updater import parse_version

    current = installed_version()
    if target.exists() and current and parse_version(current) > parse_version(__version__):
        # An old installer (e.g. left in Downloads) must never downgrade: open the installed one.
        return target
    if src != target.resolve():
        # Copy to a temp name, check it is identical, then swap in one step.
        tmp = target.with_name(f"{APP_NAME}.installing.exe")
        shutil.copy2(src, tmp)
        if _sha256(tmp) != _sha256(src):
            tmp.unlink(missing_ok=True)
            raise OSError("cópia corrompida — feche outros programas e tente de novo")
        try:
            os.replace(tmp, target)
        except PermissionError:
            # The old version is open (its exe is locked). Windows still lets us
            # rename a running exe: move it aside, put the new one in place and
            # close the old copy, so a double-click always updates.
            old = target.with_name(f"{APP_NAME}.old.exe")
            old.unlink(missing_ok=True)
            os.replace(target, old)
            os.replace(tmp, target)
            _close_running(target, old)
    for lnk in shortcut_paths():
        try:
            _create_shortcut(lnk, target, target)
        except Exception:
            pass
    try:
        _write_uninstall_entry(target)
    except OSError:
        pass
    return target


def uninstall() -> None:
    from sessiondesk import autostart

    try:
        autostart.set_autostart(False)
    except OSError:
        pass
    for lnk in shortcut_paths():
        try:
            lnk.unlink()
        except OSError:
            pass
    try:
        import winreg

        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, _UNINSTALL_KEY)
    except OSError:
        pass
    # The running exe cannot delete itself: remove the folder after we exit.
    # Settings (ID, password, saved PCs) in %LOCALAPPDATA%\SessionDesk are kept.
    folder = install_dir()
    subprocess.Popen(
        f'cmd /c ping 127.0.0.1 -n 3 >nul & rmdir /s /q "{folder}"',
        creationflags=_NO_WINDOW,
        shell=False,
    )


def message_box(text: str, title: str = APP_NAME, error: bool = False) -> None:
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10 if error else 0x40)
    except Exception:
        pass

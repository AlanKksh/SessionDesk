import os
import sys


def _run_key_name() -> str:
    return "SessionDesk"


def is_autostart_enabled() -> bool:
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_READ,
        ) as key:
            winreg.QueryValueEx(key, _run_key_name())
            return True
    except OSError:
        return False


def set_autostart(enabled: bool) -> None:
    import winreg

    run_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    if enabled:
        # --background: start minimized to the tray, ready to receive connections.
        if getattr(sys, "frozen", False):
            from sessiondesk.installer import installed_exe

            exe = installed_exe()
            target = str(exe) if exe.exists() else sys.executable
            cmd = f'"{target}" --background'
        else:
            root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
            main_py = os.path.join(root, "run.py")
            python = sys.executable.replace("python.exe", "pythonw.exe")
            cmd = f'"{python}" "{main_py}" --background'
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, run_path, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.SetValueEx(key, _run_key_name(), 0, winreg.REG_SZ, cmd)
    else:
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, run_path, 0, winreg.KEY_SET_VALUE
            ) as key:
                winreg.DeleteValue(key, _run_key_name())
        except OSError:
            pass
import os
import sys


def app_data_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = os.path.join(base, "SessionDesk")
    os.makedirs(path, exist_ok=True)
    return path


def config_path() -> str:
    return os.path.join(app_data_dir(), "config.json")


def resource_path(relative: str) -> str:
    if getattr(sys, "frozen", False):
        return os.path.join(sys._MEIPASS, relative)
    return os.path.join(os.path.dirname(__file__), relative)

def independent_env() -> dict:
    """Environment for starting ANOTHER copy of our exe as a separate program.

    Without this, PyInstaller treats it as a child of the running exe: it reuses the
    running version's unpacked files (so an update would start the OLD code) and the
    old process hangs trying to clean them up."""
    import os

    env = dict(os.environ)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env

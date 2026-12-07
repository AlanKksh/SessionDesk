"""Self-update with a signature check.

* Source 1: the latest release of a PUBLIC GitHub repo (server_config.UPDATE_REPO)
  holding version.json + SessionDesk.exe. Source 2 (fallback): our own server,
  which serves updates/version.json + updates/SessionDesk.exe.
* An update is installed ONLY if it is signed with the release key whose public
  half is built into this program (src/sessiondesk/release_key.py). A hacked
  server cannot push a fake version.
* Each Windows user's copy updates itself (own folder), and a copy that is
  hosting visitors waits until nobody is connected before restarting.
"""
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from sessiondesk import __version__
import urllib.error
import urllib.request

from sessiondesk import server_config
from sessiondesk.relay_client import _connect, parse_relay, read_line, send_line

# Plain release-download links (github.com/<repo>/releases/latest/download/...) are not
# subject to the API limit of 60 requests/hour per IP, which a notebook with several
# Windows users (one IP) would exhaust. The API is not used at all.
GITHUB_WEB = os.environ.get("SESSIONDESK_UPDATE_WEB", "https://github.com")
MIN_CHECK_INTERVAL = 300.0  # never ask GitHub more than once per 5 minutes
HTTP_HEADERS = {"User-Agent": "SessionDesk-Updater", "Accept": "*/*"}


def _http_json(url: str, timeout: float = 10.0) -> dict:
    with urllib.request.urlopen(urllib.request.Request(url, headers=HTTP_HEADERS), timeout=timeout) as r:
        return json.loads(r.read(1_000_000).decode("utf-8"))

try:
    from sessiondesk.release_key import RELEASE_PUBLIC_KEY
except ImportError:  # pragma: no cover
    RELEASE_PUBLIC_KEY = ""


def _log(msg: str) -> None:
    """Appends to %LOCALAPPDATA%/SessionDesk/update.log (kept small)."""
    try:
        from sessiondesk.paths import app_data_dir

        path = Path(app_data_dir()) / "update.log"
        if path.exists() and path.stat().st_size > 200_000:
            path.replace(path.with_suffix(".log.1"))
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{__version__}] {msg}\n")
    except OSError:
        pass


def parse_version(v: str) -> tuple[int, ...]:
    out = []
    for part in str(v).split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        out.append(int(digits) if digits else 0)
    return tuple(out)


def is_newer(remote: str, local: str = __version__) -> bool:
    return parse_version(remote) > parse_version(local)


class Updater:
    def __init__(self, relay_address: Callable[[], str], busy: Callable[[], bool], on_exit: Callable[[], None]):
        self._relay_address = relay_address
        self._busy = busy  # True while visitors are connected to this user
        self._on_exit = on_exit
        self._lock = threading.Lock()
        self.latest: str = ""
        self.status: str = ""
        self.progress: int = 0
        self.working = False
        self._info: Optional[dict] = None
        self._stop = threading.Event()
        self._last_check = 0.0

    # ---------------------------------------------------------------- info
    def snapshot(self) -> dict:
        return {
            "current": __version__,
            "latest": self.latest,
            "available": bool(self.latest and is_newer(self.latest)),
            "status": self.status,
            "progress": self.progress,
            "working": self.working,
            "canInstall": _can_self_install(),
        }

    def check(self) -> Optional[dict]:
        # The screen may ask often: reuse the last answer for a few minutes.
        if time.time() - self._last_check < MIN_CHECK_INTERVAL:
            return self._info
        self._last_check = time.time()
        has_repo = bool(getattr(server_config, "UPDATE_REPO", ""))
        info = self._check_github() if has_repo else None
        if info is None and not has_repo:
            info = self._check_relay()
        if info is None:
            return None
        self._info = info
        self.latest = str(info.get("version", ""))
        if not self.working:
            self.status = "Nova versão disponível." if is_newer(self.latest) else "Você já tem a versão mais recente."
        return info

    def _check_github(self) -> Optional[dict]:
        base = f"{GITHUB_WEB}/{server_config.UPDATE_REPO}/releases"
        try:
            info = _http_json(f"{base}/latest/download/version.json")
            version = str(info["version"])
            return {**info, "ok": True, "source": "github", "url": f"{base}/download/v{version}/SessionDesk.exe"}
        except urllib.error.HTTPError as e:
            self.status = (
                "Nenhuma atualização publicada."
                if e.code == 404
                else f"Não foi possível consultar atualizações agora (GitHub {e.code}). Tento de novo em alguns minutos."
            )
        except (OSError, ValueError, KeyError):
            self.status = "Não foi possível consultar atualizações agora. Tento de novo em alguns minutos."
        return None

    def _check_relay(self) -> Optional[dict]:
        relay = parse_relay(self._relay_address())
        if not relay:
            self.status = "Nenhuma fonte de atualização configurada."
            return None
        try:
            s = _connect(relay, timeout=8.0)
            try:
                send_line(s, {"role": "update_info"})
                s.settimeout(8.0)
                info = read_line(s)
            finally:
                s.close()
        except (OSError, ValueError):
            self.status = "Não foi possível consultar atualizações agora."
            return None
        if not info.get("ok"):
            self.status = "Nenhuma atualização publicada."
            return None
        return {**info, "source": "relay"}

    # ------------------------------------------------------------- install
    def start_install(self) -> bool:
        with self._lock:
            if self.working:
                return False
            self.working = True
        threading.Thread(target=self._install, name="Updater", daemon=True).start()
        return True

    def _install(self) -> None:
        try:
            info = self.check()
            if not info or not is_newer(str(info.get("version", ""))):
                return
            if not _can_self_install():
                self.status = "Atualização automática só funciona no programa instalado (SessionDesk.exe)."
                return
            _log(f"baixando {info.get('version')} de {info.get('source')}")
            new_exe = self._download(info)
            self.status = "Instalando e reiniciando..."
            _swap_and_restart(new_exe)
            _log(f"trocado para {info.get('version')}, reiniciando")
            # The new version waits for this process: make sure it really ends.
            threading.Timer(6.0, lambda: os._exit(0)).start()
            self._on_exit()
        except UpdateError as e:
            self.status = str(e)
            _log(f"erro: {e}")
        except Exception as e:  # never crash the app because of an update
            self.status = f"Falha na atualização: {e}"
            _log(f"falha: {e!r}")
        finally:
            self.working = False

    def _download(self, info: dict) -> Path:
        version, sha, size, sig = info["version"], info["sha256"], int(info["size"]), info["signature"]
        _verify_signature(version, sha, sig)  # before downloading 30+ MB
        target = Path(sys.executable).with_name("SessionDesk.new.exe")
        h = hashlib.sha256()
        if info.get("source") == "github":
            got = 0
            req = urllib.request.Request(str(info["url"]), headers={"User-Agent": "SessionDesk-Updater"})
            with urllib.request.urlopen(req, timeout=30) as r, open(target, "wb") as f:
                while True:
                    chunk = r.read(256 * 1024)
                    if not chunk:
                        break
                    got += len(chunk)
                    if got > size:
                        raise UpdateError("Arquivo maior que o esperado. Atualização cancelada.")
                    f.write(chunk)
                    h.update(chunk)
                    self.progress = int(got * 100 / size)
                    self.status = f"Baixando versão {version}... {self.progress}%"
            if h.hexdigest() != sha:
                target.unlink(missing_ok=True)
                raise UpdateError("Arquivo baixado não confere com a assinatura. Atualização cancelada.")
            return target
        relay = parse_relay(self._relay_address())
        s = _connect(relay, timeout=15.0)
        try:
            send_line(s, {"role": "update_get"})
            s.settimeout(30.0)
            head = read_line(s)
            if not head.get("ok") or int(head.get("size", -1)) != size:
                raise UpdateError("O servidor mudou a atualização durante o download. Tente de novo.")
            got = 0
            with open(target, "wb") as f:
                while got < size:
                    chunk = s.recv(min(256 * 1024, size - got))
                    if not chunk:
                        raise UpdateError("Download interrompido. Tente de novo.")
                    f.write(chunk)
                    h.update(chunk)
                    got += len(chunk)
                    self.progress = int(got * 100 / size)
                    self.status = f"Baixando versão {version}... {self.progress}%"
        finally:
            s.close()
        if h.hexdigest() != sha:
            target.unlink(missing_ok=True)
            raise UpdateError("Arquivo baixado não confere com a assinatura. Atualização cancelada.")
        return target

    # ---------------------------------------------------------- auto mode
    def start_auto(self, first_delay: float = 3.0, every: float = 600, auto_after: float = 12 * 3600) -> None:
        """Checks when the program opens and every 10 min; the screen shows the
        notice + "Atualizar" button. If nobody clicks it for 12 h (e.g. a PC nobody is
        sitting at), installs by itself when no visitor is connected."""

        def loop() -> None:
            self._stop.wait(first_delay)
            last_check = 0.0
            available_since = 0.0
            while not self._stop.is_set():
                if time.time() - last_check > every:
                    last_check = time.time()
                    self.check()
                if self.latest and is_newer(self.latest) and _can_self_install():
                    available_since = available_since or time.time()
                    if time.time() - available_since > auto_after and not self._busy() and not self.working:
                        self.start_install()
                else:
                    available_since = 0.0
                self._stop.wait(60)

        threading.Thread(target=loop, name="AutoUpdate", daemon=True).start()

    def nudge(self) -> None:
        """A visitor with a newer version connected: check soon instead of in hours."""
        threading.Thread(target=self.check, daemon=True).start()

    def stop(self) -> None:
        self._stop.set()


class UpdateError(Exception):
    pass


def _verify_signature(version: str, sha: str, signature_hex: str) -> None:
    if not RELEASE_PUBLIC_KEY:
        raise UpdateError("Este programa não tem chave de atualização.")
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(RELEASE_PUBLIC_KEY)).verify(
            bytes.fromhex(signature_hex), f"sessiondesk-update\n{version}\n{sha}".encode()
        )
    except Exception as e:
        raise UpdateError("Assinatura da atualização inválida — atualização recusada por segurança.") from e


def _can_self_install() -> bool:
    from sessiondesk.installer import running_from_install_dir

    return bool(getattr(sys, "frozen", False)) and running_from_install_dir()


def _swap_and_restart(new_exe: Path) -> None:
    """A running .exe cannot be overwritten but can be renamed: swap, then start the new one."""
    current = Path(sys.executable)
    old = current.with_name("SessionDesk.old.exe")
    old.unlink(missing_ok=True)
    os.replace(current, old)
    try:
        os.replace(new_exe, current)
    except OSError:
        os.replace(old, current)  # roll back
        raise
    # --after-update: the new copy waits for this process to exit before taking the ports.
    from sessiondesk.paths import independent_env

    subprocess.Popen([str(current), "--after-update", str(os.getpid())], close_fds=True, env=independent_env())


def cleanup_after_update(args: list[str]) -> None:
    """In the NEW version: wait for the old process to exit and delete the old exe."""
    if "--after-update" in args:
        try:
            pid = int(args[args.index("--after-update") + 1])
            _wait_pid_exit(pid, 20.0)
        except (ValueError, IndexError):
            time.sleep(3)
    old = Path(sys.executable).with_name("SessionDesk.old.exe")

    def remove_old() -> None:
        for _ in range(120):  # the old launcher may take a moment to release the file
            try:
                old.unlink(missing_ok=True)
                return
            except OSError:
                time.sleep(0.5)

    threading.Thread(target=remove_old, daemon=True).start()


def _wait_pid_exit(pid: int, timeout: float) -> None:
    import ctypes

    SYNCHRONIZE = 0x00100000
    handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, False, pid)
    if handle:
        ctypes.windll.kernel32.WaitForSingleObject(handle, int(timeout * 1000))
        ctypes.windll.kernel32.CloseHandle(handle)

"""Phone access WITHOUT any server: serves the mobile app and pipes a WebSocket straight
into this PC's HostServer.

Binds 127.0.0.1 only. `tailscale serve` puts a browser-trusted HTTPS (ts.net certificate)
in front of it, so only devices of the tailnet reach it, at
    https://<this-pc>.<tailnet>.ts.net:<listen_port>/
(the browser needs HTTPS for WebCrypto). The session is the same end-to-end SecureChannel a
desktop viewer uses, checked against the access password and the brute-force guard.
"""
import asyncio
import json
import mimetypes
import os
import shutil
import socket
import subprocess
import threading
from pathlib import Path
from typing import Callable, Optional

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_MANIFEST = {
    "name": "SessionDesk",
    "short_name": "SessionDesk",
    "start_url": "./",
    "display": "fullscreen",
    "orientation": "landscape",
    "background_color": "#0f1115",
    "theme_color": "#0f1115",
    "icons": [{"src": "app-icon.png", "sizes": "512x512", "type": "image/png", "purpose": "any"}],
}


def _tailscale_exe() -> Optional[str]:
    found = shutil.which("tailscale")
    if found:
        return found
    default = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Tailscale", "tailscale.exe")
    return default if os.path.isfile(default) else None


def _ts(*args: str, timeout: float = 20.0) -> subprocess.CompletedProcess:
    exe = _tailscale_exe()
    if not exe:
        raise FileNotFoundError("tailscale")
    return subprocess.run([exe, *args], capture_output=True, text=True, timeout=timeout, creationflags=_NO_WINDOW)


def static_response(static_dir: Path, path: str) -> tuple[int, str, bytes]:
    """(status, content type, body) for a GET of the phone app. Never leaves static_dir."""
    name = path.split("?", 1)[0].lstrip("/")
    if name in ("", "index.html", "mobile.html"):
        name = "mobile.html"
    if name == "manifest.webmanifest":
        return 200, "application/manifest+json", json.dumps(_MANIFEST).encode("utf-8")
    root = static_dir.resolve()
    target = (root / name).resolve()
    if root not in target.parents or not target.is_file():
        return 404, "text/plain; charset=utf-8", b"not found"
    ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    if ctype.startswith("text/") or ctype in ("application/javascript", "text/javascript"):
        ctype += "; charset=utf-8"
    return 200, ctype, target.read_bytes()


class PhoneBridge:
    """Runs in its own thread with its own asyncio loop; start()/stop() from any thread."""

    def __init__(self, static_dir: Path, https_port: int, on_incoming: Callable[[socket.socket, str, str], None]):
        self._static = static_dir
        self._https_port = https_port
        self._on_incoming = on_incoming
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._server = None
        self._thread: Optional[threading.Thread] = None
        self._served = False
        self.port = 0
        self.url = ""
        self.status = "desligado"

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        ready = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(ready,), name="PhoneBridge", daemon=True)
        self._thread.start()
        ready.wait(10)
        if self.port:
            threading.Thread(target=self._publish, name="PhoneBridgeServe", daemon=True).start()

    def stop(self) -> None:
        if self._served:
            try:
                _ts("serve", f"--https={self._https_port}", "off")
            except (OSError, subprocess.SubprocessError):
                pass
            self._served = False
        loop = self._loop
        if loop and self._server:
            loop.call_soon_threadsafe(self._server.close)
        if loop:
            loop.call_soon_threadsafe(loop.stop)
        self.status = "desligado"

    def _run(self, ready: threading.Event) -> None:
        from websockets.asyncio.server import serve

        async def open_server():
            return await serve(self._handler, "127.0.0.1", 0, process_request=self._http, max_size=None, compression=None)

        loop = asyncio.new_event_loop()
        self._loop = loop
        try:
            self._server = loop.run_until_complete(open_server())
            self.port = self._server.sockets[0].getsockname()[1]
        except OSError as e:
            self.status = f"não abriu a porta local: {e}"
            ready.set()
            return
        ready.set()
        try:
            loop.run_forever()
        finally:
            loop.close()

    def _publish(self) -> None:
        """Put Tailscale's HTTPS in front of the local port (tailnet only, never the internet)."""
        try:
            info = json.loads(_ts("status", "--json").stdout or "{}")
        except FileNotFoundError:
            self.status = "Tailscale não instalado neste PC"
            return
        except (OSError, subprocess.SubprocessError, ValueError):
            self.status = "Tailscale não respondeu"
            return
        dns = str((info.get("Self") or {}).get("DNSName") or "").rstrip(".")
        if not dns:
            self.status = "Tailscale desconectado: entre na conta do Tailscale"
            return
        if not info.get("CertDomains"):
            self.status = "Ative HTTPS no painel do Tailscale (DNS > HTTPS Certificates)"
            return
        try:
            r = _ts("serve", "--bg", "--yes", f"--https={self._https_port}", f"http://127.0.0.1:{self.port}")
        except (OSError, subprocess.SubprocessError) as e:
            self.status = f"tailscale serve falhou: {e}"
            return
        if r.returncode != 0:
            self.status = "tailscale serve falhou: " + (r.stderr or r.stdout).strip()[:160]
            return
        self._served = True
        self.url = f"https://{dns}:{self._https_port}/"
        self.status = "online"

    # ------------------------------------------------------------ HTTP + WebSocket
    def _http(self, connection, request):
        if request.path.split("?", 1)[0] == "/direct":
            return None  # go on with the WebSocket handshake
        from websockets.datastructures import Headers
        from websockets.http11 import Response

        code, ctype, body = static_response(self._static, request.path)
        headers = Headers(
            [("Content-Type", ctype), ("Content-Length", str(len(body))), ("Cache-Control", "no-cache"), ("Connection", "close")]
        )
        return Response(code, "OK" if code == 200 else "Not Found", headers, body)

    async def _handler(self, ws) -> None:
        h = ws.request.headers
        origin = (h.get("X-Forwarded-For") or "celular").split(",")[0].strip()
        who = h.get("Tailscale-User-Login") or origin
        ours, theirs = socket.socketpair()
        self._on_incoming(theirs, f"celular ({who})", origin)
        ours.setblocking(False)
        loop = asyncio.get_running_loop()

        async def up() -> None:  # phone -> PC
            async for msg in ws:
                await loop.sock_sendall(ours, msg if isinstance(msg, bytes) else msg.encode("utf-8"))

        async def down() -> None:  # PC -> phone
            while True:
                data = await loop.sock_recv(ours, 256 * 1024)
                if not data:
                    return
                await ws.send(data)

        tasks = [asyncio.create_task(up()), asyncio.create_task(down())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        except Exception:
            pass
        finally:
            for t in tasks:
                t.cancel()
            ours.close()
            try:
                await ws.close()
            except Exception:
                pass

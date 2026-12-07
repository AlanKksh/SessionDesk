"""Local channel for an assistant (agent) to use the open remote sessions while the
SessionDesk window stays behind other windows or minimized.

* Off by default (Configurações). Only a named pipe on THIS PC: no network port,
  remote clients are rejected and its ACL lets in only this Windows user.
* Works on the sessions the user already opened (tabs): the agent sees the last
  picture received and sends clicks/keys through the same encrypted channel the
  page uses. The local mouse/keyboard and the focused window are never touched.
* Emergency: Ctrl+Alt+F12 turns it off at once (also the switch in Configurações).

One JSON object per line, one answer per line:
  {"cmd":"list"}
  {"cmd":"frame","tab":"User Admin João","maxWidth":1600}
  {"cmd":"click","tab":"...","x":640,"y":180}            (button "left|right|middle", "double": true)
  {"cmd":"move","tab":"...","x":640,"y":180}
  {"cmd":"drag","tab":"...","x":10,"y":10,"toX":300,"toY":10}
  {"cmd":"type","tab":"...","text":"github.com"}
  {"cmd":"key","tab":"...","key":"Enter","modifiers":["ctrl"]}
  {"cmd":"scroll","tab":"...","x":640,"y":400,"deltaY":-360}
  {"cmd":"lastLocalInput"}
x/y use the picture returned by the last "frame" of that tab (same size/scale).
Without "tab": the tab the user is looking at, or the only one open.
"""
import base64
import ctypes
import getpass
import io
import json
import re
import struct
import threading
import time
from ctypes import wintypes
from typing import Callable, Optional

from PIL import Image

from sessiondesk.protocol import MsgType

# ---------------------------------------------------------------- sessions

_last_local_input = 0.0


def note_local_input() -> None:
    """The user moved/clicked/typed inside SessionDesk (for the agent's wait rule)."""
    global _last_local_input
    _last_local_input = time.time()


class AgentSession:
    """One open remote session (tab), as the agent sees it."""

    def __init__(self, key: str, chan, notify: Callable[[], None]):
        self.key = key
        self.chan = chan
        self._notify = notify  # tells the page "the agent is acting" (small badge)
        self.name = ""
        self.session = ""
        self.control = True
        self.active = False
        self.native_w = self.native_h = 0  # remote desktop size (input coordinates)
        self.frame_w = self.frame_h = 0  # size of the picture the tiles build
        self._lock = threading.Lock()
        self._tiles: dict[tuple[int, int], bytes] = {}
        self._dirty: set[tuple[int, int]] = set()
        self._canvas: Optional[Image.Image] = None
        self.scale = 1.0  # last "frame" picture size / native size

    @property
    def label(self) -> str:
        return self.session or self.name or self.key

    def on_screen_info(self, w: int, h: int, fw: int, fh: int) -> None:
        with self._lock:
            if (fw, fh) != (self.frame_w, self.frame_h):
                self._tiles.clear()
                self._dirty.clear()
                self._canvas = None
            self.native_w, self.native_h, self.frame_w, self.frame_h = w, h, fw, fh

    def on_tiles(self, payload: bytes) -> None:
        count = struct.unpack(">H", payload[:2])[0]
        off = 2
        with self._lock:
            for _ in range(count):
                x, y, _w, _h, n = struct.unpack(">HHHHI", payload[off : off + 12])
                off += 12
                self._tiles[(x, y)] = payload[off : off + n]
                self._dirty.add((x, y))
                off += n

    def frame(self, max_width: int = 1600) -> dict:
        with self._lock:
            if not self.frame_w or not self._tiles:
                raise AgentError("A imagem desta sessão ainda não chegou.")
            if self._canvas is None or self._canvas.size != (self.frame_w, self.frame_h):
                self._canvas = Image.new("RGB", (self.frame_w, self.frame_h))
                self._dirty = set(self._tiles)
            for pos in self._dirty:  # decode only what changed since the last frame
                try:
                    self._canvas.paste(Image.open(io.BytesIO(self._tiles[pos])), pos)
                except Exception:
                    pass
            self._dirty.clear()
            img = self._canvas.copy()
        native_w = self.native_w or img.width
        if max_width and img.width > max_width:
            img = img.resize((max_width, round(img.height * max_width / img.width)), Image.Resampling.BILINEAR)
        self.scale = img.width / float(native_w)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=80)
        return {
            "width": img.width,
            "height": img.height,
            "mime": "image/jpeg",
            "image": base64.b64encode(buf.getvalue()).decode("ascii"),
        }

    # ---- input (same messages the page sends) ----
    def _pos(self, x, y) -> tuple[int, int]:
        s = self.scale or 1.0
        px = int(round(float(x) / s))
        py = int(round(float(y) / s))
        return min(max(px, 0), max(self.native_w - 1, 0)), min(max(py, 0), max(self.native_h - 1, 0))

    def _send(self, buf: bytes) -> None:
        if not self.control:
            raise AgentError("Esta sessão está só para visualizar (sem controle).")
        try:
            self.chan.send(MsgType.INPUT, buf)
        except OSError as e:
            raise AgentError("A sessão caiu.") from e

    def _acting(self) -> None:
        try:
            self._notify()
        except Exception:
            pass

    def move(self, x, y) -> None:
        px, py = self._pos(x, y)
        self._send(struct.pack(">Bii", 1, px, py))
        self._acting()

    def click(self, x, y, button: str = "left", double: bool = False) -> None:
        b = {"left": 0, "right": 1, "middle": 2}.get(button, 0)
        px, py = self._pos(x, y)
        self._send(struct.pack(">Bii", 1, px, py))
        for _ in range(2 if double else 1):
            self._send(struct.pack(">BBBii", 2, b, 1, px, py))
            time.sleep(0.03)
            self._send(struct.pack(">BBBii", 2, b, 0, px, py))
            time.sleep(0.05)
        self._acting()

    def drag(self, x, y, to_x, to_y) -> None:
        px, py = self._pos(x, y)
        tx, ty = self._pos(to_x, to_y)
        self._send(struct.pack(">Bii", 1, px, py))
        self._send(struct.pack(">BBBii", 2, 0, 1, px, py))
        steps = 12
        for i in range(1, steps + 1):  # real movement, so drags are recognised
            time.sleep(0.02)
            self._send(struct.pack(">Bii", 1, px + (tx - px) * i // steps, py + (ty - py) * i // steps))
        time.sleep(0.05)
        self._send(struct.pack(">BBBii", 2, 0, 0, tx, ty))
        self._acting()

    def scroll(self, x, y, delta_y) -> None:
        self.move(x, y)
        # browser convention: deltaY > 0 scrolls down; Windows wheel: negative is down
        notches = max(1, min(20, round(abs(float(delta_y)) / 120) or 1))
        self._send(struct.pack(">Bi", 3, (-120 if float(delta_y) > 0 else 120) * notches))
        self._acting()

    def press_key(self, name: str, modifiers: list) -> None:
        vk = key_to_vk(name)
        mods = [MOD_VK[m] for m in (str(x).lower() for x in modifiers or []) if m in MOD_VK]
        for m in mods:
            self._send(struct.pack(">BHB", 4, m, 1))
        self._send(struct.pack(">BHB", 4, vk, 1))
        self._send(struct.pack(">BHB", 4, vk, 0))
        for m in reversed(mods):
            self._send(struct.pack(">BHB", 4, m, 0))
        self._acting()

    def type_text(self, text: str) -> None:
        # Kind 5 = text as characters (dots, accents, ç... arrive exactly as written,
        # whatever the keyboard layout). Needs SessionDesk 0.4.19+ on the other PC.
        if not text:
            return
        if len(text) > 20000:
            raise AgentError("Texto grande demais (máximo 20000 caracteres por vez).")
        for i in range(0, len(text), 1000):  # split by characters, never inside one
            self._send(b"\x05" + text[i : i + 1000].encode("utf-8"))
        self._acting()


class AgentError(Exception):
    pass


MOD_VK = {"ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "meta": 0x5B, "cmd": 0x5B}
_NAMED_VK = {
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "escape": 0x1B, "esc": 0x1B, "backspace": 0x08,
    "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23, "pageup": 0x21,
    "pagedown": 0x22, "arrowleft": 0x25, "left": 0x25, "arrowup": 0x26, "up": 0x26,
    "arrowright": 0x27, "right": 0x27, "arrowdown": 0x28, "down": 0x28, "space": 0x20, " ": 0x20,
    "capslock": 0x14, "printscreen": 0x2C, "contextmenu": 0x5D, "apps": 0x5D,
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "meta": 0x5B,
}


def key_to_vk(name: str) -> int:
    n = str(name or "").strip()
    low = n.lower()
    if low in _NAMED_VK:
        return _NAMED_VK[low]
    m = re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", low)
    if m:
        return 0x6F + int(m.group(1))
    if len(n) == 1:
        if n.isalnum() and n.isascii():
            return ord(n.upper())
        res = ctypes.windll.user32.VkKeyScanW(ctypes.c_wchar(n))
        if res != -1 and (res & 0xFF) != 0xFF:
            return res & 0xFF
    raise AgentError(f"Tecla desconhecida: {name!r}")


class Registry:
    def __init__(self):
        self._lock = threading.Lock()
        self._sessions: dict[str, AgentSession] = {}

    def add(self, s: AgentSession) -> None:
        with self._lock:
            self._sessions[s.key] = s

    def remove(self, key: str) -> None:
        with self._lock:
            self._sessions.pop(key, None)

    def all(self) -> list[AgentSession]:
        with self._lock:
            return list(self._sessions.values())

    def find(self, tab: Optional[str]) -> AgentSession:
        sessions = self.all()
        if not sessions:
            raise AgentError("Nenhuma sessão aberta no SessionDesk.")
        if tab:
            t = str(tab).strip().lower()
            for pick in (
                lambda s: s.key.lower() == t,
                lambda s: s.label.lower() == t,
                lambda s: s.name.lower() == t,
                lambda s: t in s.label.lower() or t in s.name.lower(),
            ):
                found = [s for s in sessions if pick(s)]
                if len(found) == 1:
                    return found[0]
                if len(found) > 1:
                    raise AgentError(f"Mais de uma aba combina com {tab!r}: use o nome exato (veja 'list').")
            raise AgentError(f"Nenhuma aba chamada {tab!r} (veja 'list').")
        active = [s for s in sessions if s.active]
        if len(active) == 1:
            return active[0]
        if len(sessions) == 1:
            return sessions[0]
        raise AgentError("Várias abas abertas: diga qual com \"tab\".")


registry = Registry()


def handle(req: dict) -> dict:
    cmd = str(req.get("cmd") or "")
    if cmd == "lastLocalInput":
        ago = time.time() - _last_local_input if _last_local_input else None
        return {"ok": True, "at": _last_local_input or None, "secondsAgo": None if ago is None else round(ago, 2)}
    if cmd == "list":
        return {
            "ok": True,
            "tabs": [
                {"tab": s.label, "key": s.key, "name": s.name, "session": s.session, "active": s.active,
                 "control": s.control, "width": s.native_w, "height": s.native_h}
                for s in registry.all()
            ],
        }
    s = registry.find(req.get("tab"))
    if cmd == "frame":
        return {"ok": True, "tab": s.label, **s.frame(int(req.get("maxWidth") or 1600))}
    if cmd == "click":
        s.click(req["x"], req["y"], str(req.get("button") or "left"), bool(req.get("double")))
    elif cmd == "move":
        s.move(req["x"], req["y"])
    elif cmd == "drag":
        s.drag(req["x"], req["y"], req["toX"], req["toY"])
    elif cmd == "type":
        s.type_text(str(req.get("text") or ""))
    elif cmd == "key":
        s.press_key(str(req.get("key") or ""), list(req.get("modifiers") or []))
    elif cmd == "scroll":
        s.scroll(req.get("x", 0), req.get("y", 0), req.get("deltaY", 0))
    else:
        raise AgentError(f"Comando desconhecido: {cmd!r}")
    return {"ok": True}


# ---------------------------------------------------------------- named pipe

kernel32 = ctypes.windll.kernel32
advapi32 = ctypes.windll.advapi32

PIPE_ACCESS_DUPLEX = 0x00000003
FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
PIPE_TYPE_BYTE = 0x0
PIPE_READMODE_BYTE = 0x0
PIPE_WAIT = 0x0
PIPE_REJECT_REMOTE_CLIENTS = 0x00000008
PIPE_UNLIMITED_INSTANCES = 255
ERROR_PIPE_CONNECTED = 535
INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wintypes.BOOL)]


kernel32.CreateNamedPipeW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
    wintypes.DWORD, ctypes.POINTER(SECURITY_ATTRIBUTES),
]
kernel32.CreateNamedPipeW.restype = wintypes.HANDLE
kernel32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
kernel32.DisconnectNamedPipe.argtypes = [wintypes.HANDLE]
kernel32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
kernel32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenThread.restype = wintypes.HANDLE
kernel32.CancelSynchronousIo.argtypes = [wintypes.HANDLE]
kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
kernel32.CreateFileW.restype = wintypes.HANDLE
advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
]


def pipe_name() -> str:
    # Pipe names are machine-wide: one per Windows user, so users never collide.
    user = re.sub(r"[^A-Za-z0-9_.-]", "_", getpass.getuser() or "user")
    return rf"\\.\pipe\SessionDesk.Agent.{user}"


def _current_user_sid() -> str:
    TOKEN_QUERY, TokenUser = 0x0008, 1
    token = wintypes.HANDLE()
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)):
        raise OSError("OpenProcessToken")
    try:
        size = wintypes.DWORD()
        advapi32.GetTokenInformation(token, TokenUser, None, 0, ctypes.byref(size))
        buf = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(token, TokenUser, buf, size, ctypes.byref(size)):
            raise OSError("GetTokenInformation")
        psid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
        out = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(ctypes.c_void_p(psid), ctypes.byref(out)):
            raise OSError("ConvertSidToStringSid")
        try:
            return out.value
        finally:
            kernel32.LocalFree(out)
    finally:
        kernel32.CloseHandle(token)


def _security_attributes() -> SECURITY_ATTRIBUTES:
    # Protected DACL: full access for this Windows user only; nobody else (not even
    # other users of this PC) can open the pipe.
    sddl = f"D:P(A;;GA;;;{_current_user_sid()})"
    sd = ctypes.c_void_p()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(sd), None):
        raise OSError("ConvertStringSecurityDescriptorToSecurityDescriptor")
    return SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), sd, False)


class AgentPipeServer:
    def __init__(self, on_status: Optional[Callable[[str], None]] = None):
        self._on_status = on_status
        self._enabled = threading.Event()
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._clients: dict[int, int] = {}  # pipe handle -> its thread handle
        self.error = ""

    @property
    def enabled(self) -> bool:
        return self._enabled.is_set()

    def set_enabled(self, on: bool) -> None:
        with self._lock:
            if on and not self._enabled.is_set():
                self._enabled.set()
                self.error = ""
                self._thread = threading.Thread(target=self._serve, name="AgentPipe", daemon=True)
                self._thread.start()
            elif not on and self._enabled.is_set():
                self._enabled.clear()
                # Kick connected agents off right away: cancel their pending read (a
                # synchronous pipe would make any other call wait behind it); each
                # client thread then closes its own pipe.
                for th in list(self._clients.values()):
                    kernel32.CancelSynchronousIo(th)
                self._wake()

    def _wake(self) -> None:
        # Unblocks the ConnectNamedPipe waiting for the next agent.
        h = kernel32.CreateFileW(pipe_name(), 0xC0000000, 0, None, 3, 0, None)
        if h and h != INVALID_HANDLE_VALUE:
            kernel32.CloseHandle(h)

    def _serve(self) -> None:
        try:
            sa = _security_attributes()
        except OSError as e:
            self.error = f"Não foi possível proteger o canal: {e}"
            self._enabled.clear()
            return
        first = True
        while self._enabled.is_set():
            flags = PIPE_ACCESS_DUPLEX | (FILE_FLAG_FIRST_PIPE_INSTANCE if first else 0)
            h = kernel32.CreateNamedPipeW(
                pipe_name(), flags, PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
                PIPE_UNLIMITED_INSTANCES, 1 << 20, 1 << 16, 0, ctypes.byref(sa),
            )
            if not h or h == INVALID_HANDLE_VALUE:
                # Someone else owns this name (should never happen): refuse to run.
                self.error = "O canal do agente já está em uso por outro programa."
                self._enabled.clear()
                return
            first = False
            ok = kernel32.ConnectNamedPipe(h, None) or ctypes.GetLastError() == ERROR_PIPE_CONNECTED
            if not ok or not self._enabled.is_set():
                kernel32.CloseHandle(h)
                continue
            threading.Thread(target=self._client, args=(h,), daemon=True).start()

    def _client(self, h) -> None:
        THREAD_TERMINATE = 0x0001  # the access CancelSynchronousIo needs
        th = kernel32.OpenThread(THREAD_TERMINATE, False, kernel32.GetCurrentThreadId())
        self._clients[h] = th
        buf = ctypes.create_string_buffer(65536)
        pending = b""
        try:
            while self._enabled.is_set():
                got = wintypes.DWORD()
                if not kernel32.ReadFile(h, buf, len(buf), ctypes.byref(got), None) or not got.value:
                    break
                pending += buf.raw[: got.value]
                if len(pending) > 4 << 20:
                    break
                while b"\n" in pending:
                    line, pending = pending.split(b"\n", 1)
                    if not line.strip():
                        continue
                    if not self._enabled.is_set():
                        return  # switched off meanwhile: do nothing more
                    answer = self._answer(line)
                    data = (json.dumps(answer, ensure_ascii=False) + "\n").encode("utf-8")
                    written = wintypes.DWORD()
                    if not kernel32.WriteFile(h, data, len(data), ctypes.byref(written), None):
                        return
        finally:
            self._clients.pop(h, None)
            kernel32.DisconnectNamedPipe(h)
            kernel32.CloseHandle(h)
            if th:
                kernel32.CloseHandle(th)

    @staticmethod
    def _answer(line: bytes) -> dict:
        try:
            req = json.loads(line.decode("utf-8"))
            if not isinstance(req, dict):
                raise AgentError("Mande um objeto JSON por linha.")
            out = handle(req)
            if "id" in req:
                out["id"] = req["id"]
            return out
        except AgentError as e:
            return {"ok": False, "error": str(e)}
        except (ValueError, KeyError, TypeError) as e:
            return {"ok": False, "error": f"Pedido inválido: {e}"}
        except Exception as e:  # never crash the app
            return {"ok": False, "error": f"Falha: {e}"}


# ---------------------------------------------------------------- emergency hotkey

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x0001, 0x0002, 0x0004, 0x4000
VK_F12 = 0x7B
WM_HOTKEY = 0x0312
HOTKEY_TEXT = "Ctrl+Alt+F12"


def start_emergency_hotkey(on_press: Callable[[], None]) -> None:
    """Ctrl+Alt+F12 anywhere on this PC turns the agent channel off
    (Ctrl+Alt+Shift+F12 if another program already uses the first one)."""

    def loop() -> None:
        global HOTKEY_TEXT
        user32 = ctypes.windll.user32
        if user32.RegisterHotKey(None, 0x5D01, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_F12):
            HOTKEY_TEXT = "Ctrl+Alt+F12"
        elif user32.RegisterHotKey(None, 0x5D01, MOD_CONTROL | MOD_ALT | MOD_SHIFT | MOD_NOREPEAT, VK_F12):
            HOTKEY_TEXT = "Ctrl+Alt+Shift+F12"
        else:
            HOTKEY_TEXT = "indisponível (use a opção em Configurações)"
            return
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY:
                try:
                    on_press()
                except Exception:
                    pass

    threading.Thread(target=loop, name="AgentHotkey", daemon=True).start()

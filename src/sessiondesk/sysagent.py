"""SYSTEM agent: one per Windows session, started by the SessionDesk service.

Why: a normal program cannot see or drive windows that run as administrator
(PowerShell as admin, Task Manager...) nor the UAC prompt and the lock screen,
which live on a separate protected desktop. This agent runs as SYSTEM inside the
session, follows whatever desktop is on screen (normal / lock / UAC) and does the
two things that need it: capture the screen and inject mouse/keyboard.

The SessionDesk of the session's user (network, ID, account, permissions) stays
as it is and asks this agent through a local named pipe:
  \\\\.\\pipe\\SessionDesk.SysAgent.<session id>
* The pipe's owner is SYSTEM and only SYSTEM + the session's user may open it.
  A client refuses to talk to a pipe whose owner is not SYSTEM, so another user
  of the PC cannot pretend to be the agent of someone else's session.
* No network port.

Messages: [u8 op][u32 length][payload], one answer per request.
  HELLO  -> {"version", "session", "desktop"}
  GRAB   (u8 full) -> screen changes as JPEG tiles (see pack_grab)
  INPUT  (the same input payload the viewer sends) -> empty answer
  QUIT   -> empty answer, then the agent exits (used by the service on updates)
"""
import ctypes
import json
import struct
import threading
import time
from ctypes import wintypes
from typing import Optional

OP_HELLO, OP_GRAB, OP_INPUT, OP_QUIT, OP_ERROR = 1, 2, 3, 4, 255
SYSTEM_SID = "S-1-5-18"

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)
wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)

INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
OPEN_EXISTING = 3
PIPE_ACCESS_DUPLEX = 0x3
FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
PIPE_REJECT_REMOTE_CLIENTS = 0x8
ERROR_PIPE_CONNECTED = 535
ERROR_PIPE_BUSY = 231


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wintypes.BOOL)]


kernel32.CreateNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                      wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(SECURITY_ATTRIBUTES)]
kernel32.CreateNamedPipeW.restype = wintypes.HANDLE
kernel32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
kernel32.DisconnectNamedPipe.argtypes = [wintypes.HANDLE]
kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                 wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
kernel32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
kernel32.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
kernel32.LocalFree.argtypes = [ctypes.c_void_p]
advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
advapi32.GetSecurityInfo.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
                                     ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                         ctypes.POINTER(wintypes.DWORD)]
wtsapi32.WTSQueryUserToken.argtypes = [wintypes.ULONG, ctypes.POINTER(wintypes.HANDLE)]


def pipe_name(session_id: int) -> str:
    return rf"\\.\pipe\SessionDesk.SysAgent.{int(session_id)}"


def current_session_id() -> int:
    sid = wintypes.DWORD()
    kernel32.ProcessIdToSessionId(kernel32.GetCurrentProcessId(), ctypes.byref(sid))
    return int(sid.value)


# ------------------------------------------------------------------ pipe I/O
def _read_exact(h, n: int) -> bytes:
    out = bytearray()
    buf = ctypes.create_string_buffer(min(max(n, 1), 1 << 20))
    while len(out) < n:
        got = wintypes.DWORD()
        want = min(n - len(out), len(buf))
        if not kernel32.ReadFile(h, buf, want, ctypes.byref(got), None) or not got.value:
            raise ConnectionError("agent pipe closed")
        out += buf.raw[: got.value]
    return bytes(out)


def _write_all(h, data: bytes) -> None:
    view = memoryview(data)
    while view:
        done = wintypes.DWORD()
        chunk = bytes(view[: 1 << 20])
        if not kernel32.WriteFile(h, chunk, len(chunk), ctypes.byref(done), None) or not done.value:
            raise ConnectionError("agent pipe closed")
        view = view[done.value:]


def send_msg(h, op: int, payload: bytes = b"") -> None:
    _write_all(h, struct.pack(">BI", op, len(payload)) + payload)


def recv_msg(h) -> tuple[int, bytes]:
    op, n = struct.unpack(">BI", _read_exact(h, 5))
    if n > 64 * 1024 * 1024:
        raise ConnectionError("agent message too large")
    return op, (_read_exact(h, n) if n else b"")


# ------------------------------------------------------------------ security
def _sid_to_str(psid) -> str:
    out = wintypes.LPWSTR()
    if not advapi32.ConvertSidToStringSidW(psid, ctypes.byref(out)):
        return ""
    try:
        return out.value or ""
    finally:
        kernel32.LocalFree(out)


def session_user_sid(session_id: int) -> str:
    """SID of the user logged on to a session (needs SYSTEM)."""
    token = wintypes.HANDLE()
    if not wtsapi32.WTSQueryUserToken(session_id, ctypes.byref(token)):
        raise OSError(ctypes.get_last_error(), "WTSQueryUserToken")
    try:
        size = wintypes.DWORD()
        advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))  # TokenUser
        buf = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(token, 1, buf, size, ctypes.byref(size)):
            raise OSError(ctypes.get_last_error(), "GetTokenInformation")
        return _sid_to_str(ctypes.c_void_p(ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]))
    finally:
        kernel32.CloseHandle(token)


def _pipe_security(user_sid: str) -> SECURITY_ATTRIBUTES:
    # Owner SYSTEM (a normal user cannot create an object owned by SYSTEM: that is
    # what clients check); access: SYSTEM and the session's user only.
    sddl = f"O:SYG:SYD:P(A;;GA;;;SY)(A;;GRGW;;;{user_sid})"
    sd = ctypes.c_void_p()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(sd), None):
        raise OSError(ctypes.get_last_error(), "security descriptor")
    return SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), sd, False)


def pipe_owner_is_system(h) -> bool:
    SE_KERNEL_OBJECT, OWNER_SECURITY_INFORMATION = 6, 0x1
    owner = ctypes.c_void_p()
    sd = ctypes.c_void_p()
    if advapi32.GetSecurityInfo(h, SE_KERNEL_OBJECT, OWNER_SECURITY_INFORMATION, ctypes.byref(owner),
                                None, None, None, ctypes.byref(sd)) != 0:
        return False
    try:
        return _sid_to_str(owner) == SYSTEM_SID
    finally:
        kernel32.LocalFree(sd)


def open_agent_pipe(session_id: int, timeout_ms: int = 300) -> Optional[int]:
    """Connects to the SYSTEM agent of a session; None if it is not running (or fake)."""
    name = pipe_name(session_id)
    for _ in range(3):
        h = kernel32.CreateFileW(name, GENERIC_READ | GENERIC_WRITE, 0, None, OPEN_EXISTING, 0, None)
        if h and h != INVALID_HANDLE_VALUE:
            if pipe_owner_is_system(h):
                return h
            kernel32.CloseHandle(h)  # someone else made this pipe: never use it
            return None
        if ctypes.get_last_error() != ERROR_PIPE_BUSY or not kernel32.WaitNamedPipeW(name, timeout_ms):
            return None
    return None


# ------------------------------------------------------------------ desktop
DESKTOP_ALL = 0x01FF | 0x000F0000  # all DESKTOP_* rights + standard rights
UOI_NAME = 2
user32.OpenInputDesktop.restype = wintypes.HANDLE
user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
user32.CloseDesktop.argtypes = [wintypes.HANDLE]
user32.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                             ctypes.POINTER(wintypes.DWORD)]


class DesktopFollower:
    """Keeps the calling thread on the desktop that is on screen now
    (Default, or Winlogon for the lock screen and UAC prompts)."""

    def __init__(self):
        self.name = ""
        self._handle = None

    def sync(self) -> bool:
        """Returns True if the thread moved to another desktop (re-open capture)."""
        h = user32.OpenInputDesktop(0, False, DESKTOP_ALL)
        if not h:
            return False
        buf = ctypes.create_unicode_buffer(256)
        need = wintypes.DWORD()
        user32.GetUserObjectInformationW(h, UOI_NAME, buf, ctypes.sizeof(buf), ctypes.byref(need))
        if buf.value == self.name:
            user32.CloseDesktop(h)
            return False
        if not user32.SetThreadDesktop(h):
            user32.CloseDesktop(h)
            return False
        if self._handle:
            user32.CloseDesktop(self._handle)
        self._handle = h
        self.name = buf.value
        return True


# ------------------------------------------------------------------ grab format
def pack_grab(native_w, native_h, left, top, frame_w, frame_h, tiles: dict) -> bytes:
    head = struct.pack(">IIiiIII", native_w, native_h, left, top, frame_w, frame_h, len(tiles))
    return head + b"".join(struct.pack(">II", i, len(j)) + j for i, j in tiles.items())


def unpack_grab(data: bytes):
    native_w, native_h, left, top, frame_w, frame_h, n = struct.unpack(">IIiiIII", data[:28])
    off = 28
    tiles = {}
    for _ in range(n):
        i, ln = struct.unpack(">II", data[off: off + 8])
        off += 8
        tiles[i] = data[off: off + ln]
        off += ln
    return native_w, native_h, left, top, frame_w, frame_h, tiles


# ------------------------------------------------------------------ agent (server side)
def run_agent() -> int:
    """Entry point of `SessionDesk.exe --agent` (started by the service as SYSTEM)."""
    from sessiondesk import __version__

    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        pass
    session = current_session_id()
    try:
        sa = _pipe_security(session_user_sid(session))
    except OSError:
        return 2  # no user in this session (yet)
    stop = threading.Event()
    first = True
    while not stop.is_set():
        flags = PIPE_ACCESS_DUPLEX | (FILE_FLAG_FIRST_PIPE_INSTANCE if first else 0)
        h = kernel32.CreateNamedPipeW(pipe_name(session), flags, PIPE_REJECT_REMOTE_CLIENTS, 255,
                                      1 << 20, 1 << 16, 0, ctypes.byref(sa))
        if not h or h == INVALID_HANDLE_VALUE:
            return 3  # name taken (another agent, or someone squatting): refuse to run
        first = False
        ok = kernel32.ConnectNamedPipe(h, None) or ctypes.get_last_error() == ERROR_PIPE_CONNECTED
        if not ok:
            kernel32.CloseHandle(h)
            continue
        threading.Thread(target=_serve_client, args=(h, session, __version__, stop), daemon=True).start()
    return 0


def _serve_client(h, session: int, version: str, stop: threading.Event) -> None:
    from sessiondesk.capture import TILE, ScreenCapturer, changed_tiles
    from sessiondesk.input_inject import apply_input_payload

    desk = DesktopFollower()
    desk.sync()
    capturer: Optional[ScreenCapturer] = None
    prev: Optional[bytes] = None
    try:
        while True:
            op, payload = recv_msg(h)
            if op == OP_HELLO:
                send_msg(h, OP_HELLO, json.dumps({"version": version, "session": session, "desktop": desk.name}).encode())
            elif op == OP_GRAB:
                try:
                    if desk.sync() or capturer is None:
                        if capturer is not None:
                            capturer.close()
                        capturer = ScreenCapturer()  # bound to the desktop now on screen
                        prev = None
                    if payload[:1] == b"\x01":
                        prev = None  # the SessionDesk asked for the full picture
                    if capturer.select(payload[1] if len(payload) > 1 else 0):
                        prev = None  # monitor changed: send the full picture of the new one
                    if capturer.needs_scaling():
                        img = capturer.grab()
                        w, h_ = img.size
                        cur = img.tobytes()
                        changed = changed_tiles(prev, cur, w, h_)
                    else:
                        w, h_, cur, _shot = capturer.grab_raw()
                        changed = changed_tiles(prev, cur, w, h_, bpp=4)
                        img = capturer.raw_to_image(w, h_, cur) if changed else None
                    prev = cur
                    cols = (w + TILE - 1) // TILE
                    tiles = {}
                    for i in changed:
                        r, c = divmod(i, cols)
                        box = (c * TILE, r * TILE, min(w, (c + 1) * TILE), min(h_, (r + 1) * TILE))
                        tiles[i] = capturer.encode_tile(img, box)
                    nw, nh = capturer.primary_size()
                    send_msg(h, OP_GRAB, pack_grab(nw, nh, capturer.left, capturer.top, w, h_, tiles))
                except (ConnectionError, OSError) as e:
                    if isinstance(e, ConnectionError):
                        raise
                    capturer = None
                    send_msg(h, OP_ERROR, str(e).encode()[:300])
                except Exception as e:  # screen not available right now (resolution change...)
                    capturer = None
                    send_msg(h, OP_ERROR, str(e).encode()[:300])
            elif op == OP_INPUT:
                desk.sync()  # type into the lock screen / UAC prompt too
                try:
                    nw, nh, left, top = struct.unpack(">IIii", payload[:16])
                    apply_input_payload(payload[16:], nw, nh, left, top)
                except Exception:
                    pass
                send_msg(h, OP_INPUT)
            elif op == OP_QUIT:
                send_msg(h, OP_QUIT)
                stop.set()
                kernel32.ExitProcess(0)
            else:
                send_msg(h, OP_ERROR, b"unknown op")
    except ConnectionError:
        pass
    finally:
        if capturer is not None:
            try:
                capturer.close()
            except Exception:
                pass
        kernel32.DisconnectNamedPipe(h)
        kernel32.CloseHandle(h)


# ------------------------------------------------------------------ client (SessionDesk side)
class AgentClient:
    """Connection of the user's SessionDesk to the SYSTEM agent of its session.
    Two pipes: one for the picture and one for input, so a click never waits
    behind a screen capture."""

    def __init__(self, session_id: Optional[int] = None):
        self.session = current_session_id() if session_id is None else session_id
        self._grab_h = None
        self._input_h = None
        self._grab_lock = threading.Lock()
        self._input_lock = threading.Lock()
        self.info: dict = {}

    def connect(self) -> bool:
        self.close()
        g = open_agent_pipe(self.session)
        if not g:
            return False
        i = open_agent_pipe(self.session)
        if not i:
            kernel32.CloseHandle(g)
            return False
        try:
            send_msg(g, OP_HELLO)
            op, data = recv_msg(g)
            self.info = json.loads(data.decode("utf-8")) if op == OP_HELLO else {}
        except (ConnectionError, ValueError):
            kernel32.CloseHandle(g)
            kernel32.CloseHandle(i)
            return False
        self._grab_h, self._input_h = g, i
        return True

    @property
    def connected(self) -> bool:
        return bool(self._grab_h and self._input_h)

    def grab(self, full: bool, mon: int = 0):
        with self._grab_lock:
            if not self._grab_h:
                raise ConnectionError("agent not connected")
            send_msg(self._grab_h, OP_GRAB, bytes((1 if full else 0, mon & 0xFF)))
            op, data = recv_msg(self._grab_h)
        if op == OP_ERROR:
            raise RuntimeError(data.decode("utf-8", "replace"))
        return unpack_grab(data)

    def send_input(self, payload: bytes, native_w: int, native_h: int, left: int, top: int) -> None:
        with self._input_lock:
            if not self._input_h:
                raise ConnectionError("agent not connected")
            send_msg(self._input_h, OP_INPUT, struct.pack(">IIii", native_w, native_h, left, top) + payload)
            recv_msg(self._input_h)

    def close(self) -> None:
        for name in ("_grab_h", "_input_h"):
            h = getattr(self, name)
            if h:
                try:
                    kernel32.CloseHandle(h)
                except Exception:
                    pass
                setattr(self, name, None)


def agent_hello(session_id: int) -> Optional[dict]:
    """Used by the service: is the agent of this session running, and which version?"""
    h = open_agent_pipe(session_id, timeout_ms=500)
    if not h:
        return None
    try:
        send_msg(h, OP_HELLO)
        op, data = recv_msg(h)
        return json.loads(data.decode("utf-8")) if op == OP_HELLO else None
    except (ConnectionError, ValueError):
        return None
    finally:
        kernel32.CloseHandle(h)


def agent_quit(session_id: int) -> None:
    h = open_agent_pipe(session_id, timeout_ms=500)
    if not h:
        return
    try:
        send_msg(h, OP_QUIT)
        recv_msg(h)
    except ConnectionError:
        pass
    finally:
        kernel32.CloseHandle(h)

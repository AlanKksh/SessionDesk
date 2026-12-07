import ctypes
import struct
from ctypes import wintypes


user32 = ctypes.windll.user32
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
KEYEVENTF_KEYUP = 0x0002


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", INPUT_UNION)]


def _send(inputs):
    arr = (INPUT * len(inputs))(*inputs)
    sent = user32.SendInput(len(inputs), ctypes.byref(arr), ctypes.sizeof(INPUT))
    if sent != len(inputs):
        raise RuntimeError("SendInput failed")


MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 76, 77, 78, 79


def move_cursor(x: int, y: int) -> None:
    """A real mouse movement (SendInput), not SetCursorPos: SetCursorPos only
    "teleports" the pointer, so drags (taskbar icons, tabs, windows) were not seen.
    x/y are virtual-desktop pixels; SendInput wants 0..65535 over the whole desktop."""
    vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    vw = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
    vh = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
    if vw <= 1 or vh <= 1:
        user32.SetCursorPos(int(x), int(y))
        return
    # Windows turns it back into pixel = floor(a * size / 65536): round up to hit exactly.
    ax = min(65535, -(-(int(x) - vx) * 65536 // vw))
    ay = min(65535, -(-(int(y) - vy) * 65536 // vh))
    inp = INPUT(
        type=INPUT_MOUSE,
        u=INPUT_UNION(
            mi=MOUSEINPUT(
                dx=ax,
                dy=ay,
                mouseData=0,
                dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                time=0,
                dwExtraInfo=None,
            )
        ),
    )
    try:
        _send([inp])
    except RuntimeError:
        user32.SetCursorPos(int(x), int(y))


def mouse_button(button: int, down: bool) -> None:
    flags = {
        (0, True): MOUSEEVENTF_LEFTDOWN,
        (0, False): MOUSEEVENTF_LEFTUP,
        (1, True): MOUSEEVENTF_RIGHTDOWN,
        (1, False): MOUSEEVENTF_RIGHTUP,
        (2, True): MOUSEEVENTF_MIDDLEDOWN,
        (2, False): MOUSEEVENTF_MIDDLEUP,
    }[(button, down)]
    inp = INPUT(type=INPUT_MOUSE, u=INPUT_UNION(mi=MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=flags, time=0, dwExtraInfo=None)))
    _send([inp])


def mouse_wheel(delta: int) -> None:
    inp = INPUT(
        type=INPUT_MOUSE,
        u=INPUT_UNION(
            mi=MOUSEINPUT(
                dx=0,
                dy=0,
                mouseData=int(delta),
                dwFlags=MOUSEEVENTF_WHEEL,
                time=0,
                dwExtraInfo=None,
            )
        ),
    )
    _send([inp])


KEYEVENTF_EXTENDEDKEY = 0x0001
# Arrows, Ins/Del/Home/End/PgUp/PgDn, Win keys, Apps, Num/, right Ctrl/Alt
_EXTENDED_VK = {
    0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E,
    0x5B, 0x5C, 0x5D, 0x6F, 0x90, 0xA3, 0xA5, 0x2C,
}
MAPVK_VK_TO_VSC = 0


def key_event(vk: int, down: bool) -> None:
    vk = int(vk)
    flags = 0 if down else KEYEVENTF_KEYUP
    if vk in _EXTENDED_VK:
        flags |= KEYEVENTF_EXTENDEDKEY
    scan = user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC) & 0xFFFF
    inp = INPUT(
        type=INPUT_KEYBOARD,
        u=INPUT_UNION(
            ki=KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=None)
        ),
    )
    _send([inp])


KEYEVENTF_UNICODE = 0x0004


def type_text(text: str) -> None:
    """Types text as characters (KEYEVENTF_UNICODE): dots, accents, ç, emoji arrive
    exactly as written whatever the keyboard layout of either PC."""
    batch = []
    for ch in text:
        if ch == "\r":
            continue
        if ch in ("\n", "\t"):
            vk = 0x0D if ch == "\n" else 0x09
            for flags in (0, KEYEVENTF_KEYUP):
                batch.append(INPUT(type=INPUT_KEYBOARD, u=INPUT_UNION(ki=KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=None))))
            continue
        units = ch.encode("utf-16-le")
        for i in range(0, len(units), 2):  # emoji = 2 UTF-16 units
            code = int.from_bytes(units[i : i + 2], "little")
            for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
                batch.append(INPUT(type=INPUT_KEYBOARD, u=INPUT_UNION(ki=KEYBDINPUT(wVk=0, wScan=code, dwFlags=flags, time=0, dwExtraInfo=None))))
        if len(batch) >= 200:
            _send(batch)
            batch = []
    if batch:
        _send(batch)


def apply_input_payload(payload: bytes, remote_w: int, remote_h: int, left: int = 0, top: int = 0) -> None:
    """x/y arrive relative to the whole desktop image; left/top = virtual screen origin."""
    if len(payload) < 1:
        return

    def place(x: int, y: int) -> None:
        x = min(max(x, 0), max(remote_w - 1, 0))
        y = min(max(y, 0), max(remote_h - 1, 0))
        move_cursor(x + left, y + top)

    kind = payload[0]
    if kind == 1 and len(payload) >= 9:
        x, y = struct.unpack(">ii", payload[1:9])
        place(x, y)
    elif kind == 2 and len(payload) >= 11:
        button, down = payload[1], bool(payload[2])
        if button > 2:
            return
        x, y = struct.unpack(">ii", payload[3:11])
        place(x, y)
        mouse_button(button, down)
    elif kind == 3 and len(payload) >= 5:
        delta, = struct.unpack(">i", payload[1:5])
        mouse_wheel(delta)
    elif kind == 4 and len(payload) >= 4:
        vk, down = struct.unpack(">HB", payload[1:4])
        key_event(vk, down)
    elif kind == 5 and len(payload) > 1:
        type_text(payload[1:].decode("utf-8", "replace")[:5000])
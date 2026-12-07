"""Windows clipboard (text) for the shared Ctrl+C / Ctrl+V between the two PCs.

Each Windows session has its own clipboard; this reads/writes the one of the
session this process runs in. Changes are detected with GetClipboardSequenceNumber
(cheap, no window needed).
"""
import ctypes
import threading
import time
from ctypes import wintypes
from typing import Callable, Optional

MAX_TEXT = 1_000_000  # characters; bigger copies are not shared

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = wintypes.LPVOID
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalSize.restype = ctypes.c_size_t


def _open(tries: int = 10) -> bool:
    # Another program may be holding the clipboard for a moment.
    for _ in range(tries):
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.02)
    return False


def sequence() -> int:
    return int(user32.GetClipboardSequenceNumber())


def get_text() -> Optional[str]:
    """Current clipboard text, or None (no text, or clipboard busy)."""
    if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return None
    if not _open():
        return None
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            max_chars = kernel32.GlobalSize(handle) // 2
            text = ctypes.wstring_at(ptr, max_chars)
            return text.split("\0", 1)[0]
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def set_text(text: str) -> bool:
    data = ctypes.create_unicode_buffer(text)
    size = ctypes.sizeof(data)
    if not _open():
        return False
    try:
        user32.EmptyClipboard()
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, size)
        if not handle:
            return False
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            kernel32.GlobalFree(handle)
            return False
        ctypes.memmove(ptr, data, size)
        kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            kernel32.GlobalFree(handle)  # still ours only if Windows refused it
            return False
        return True
    finally:
        user32.CloseClipboard()


class ClipboardSync:
    """One link of the shared clipboard (one remote session).

    * on_local_copy(text) is called when something NEW is copied on this PC.
    * received(text) puts what was copied on the other PC into this clipboard.
    The last text seen on either side is remembered, so a text that came from the
    other PC is not sent back to it (no endless ping-pong).
    """

    def __init__(self, on_local_copy: Callable[[str], None], interval: float = 0.3):
        self._on_local_copy = on_local_copy
        self._interval = interval
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._last = get_text()  # what is already there when connecting is not sent
        self._seq = sequence()

    def start(self) -> "ClipboardSync":
        threading.Thread(target=self._loop, name="ClipboardSync", daemon=True).start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def received(self, text: str) -> None:
        if not isinstance(text, str) or len(text) > MAX_TEXT:
            return
        with self._lock:
            if text == self._last:
                return
            self._last = text
        set_text(text)

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                seq = sequence()
                if seq == self._seq:
                    continue
                self._seq = seq
                text = get_text()
                if text is None or len(text) > MAX_TEXT:
                    continue
                with self._lock:
                    if text == self._last:
                        continue
                    self._last = text
                self._on_local_copy(text)
            except Exception:
                pass  # never break the remote session because of the clipboard

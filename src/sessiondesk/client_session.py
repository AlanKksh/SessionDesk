import socket
import struct
import threading
from typing import Optional

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap

from sessiondesk.protocol import (
    MsgType,
    pack_auth,
    pack_message,
    read_message,
    unpack_screen_info,
)


class RemoteClient(QObject):
    frame_ready = Signal(QPixmap)
    disconnected = Signal(str)
    connected = Signal(int, int)

    def __init__(self, host: str, port: int, password: str):
        super().__init__()
        self._host = host
        self._port = port
        self._password = password
        self._sock: Optional[socket.socket] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._remote_w = 1
        self._remote_h = 1
        self._send_lock = threading.Lock()
        self._latest_jpeg: Optional[bytes] = None
        self._frame_lock = threading.Lock()
        self._ui_timer = QTimer(self)
        self._ui_timer.setInterval(16)
        self._ui_timer.timeout.connect(self._flush_frame)

    @property
    def remote_size(self) -> tuple[int, int]:
        return self._remote_w, self._remote_h

    def connect_and_run(self) -> None:
        self._stop.clear()
        self._ui_timer.start()
        self._thread = threading.Thread(target=self._run, name="RemoteClient", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._ui_timer.stop()
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
        if self._thread:
            self._thread.join(timeout=2.0)

    def _flush_frame(self) -> None:
        jpeg = None
        with self._frame_lock:
            jpeg = self._latest_jpeg
            self._latest_jpeg = None
        if not jpeg:
            return
        img = QImage.fromData(jpeg, "JPEG")
        if not img.isNull():
            self.frame_ready.emit(QPixmap.fromImage(img))

    def _run(self) -> None:
        try:
            sock = socket.create_connection((self._host, self._port), timeout=12.0)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 512 * 1024)
            except OSError:
                pass
            self._sock = sock
            sock.sendall(pack_auth(self._password))
            msg_type, _ = read_message(sock)
            if msg_type != MsgType.AUTH_OK:
                self.disconnected.emit("Senha incorreta ou acesso recusado.")
                return
            msg_type, payload = read_message(sock)
            if msg_type == MsgType.SCREEN_INFO:
                self._remote_w, self._remote_h = unpack_screen_info(payload)
                self.connected.emit(self._remote_w, self._remote_h)
            while not self._stop.is_set():
                msg_type, payload = read_message(sock)
                if msg_type == MsgType.FRAME:
                    with self._frame_lock:
                        self._latest_jpeg = payload
        except (OSError, ConnectionError, struct.error) as e:
            if not self._stop.is_set():
                self.disconnected.emit(str(e))
        finally:
            if self._sock:
                try:
                    self._sock.close()
                except OSError:
                    pass

    def send_input(self, payload: bytes) -> None:
        if not self._sock:
            return
        data = pack_message(MsgType.INPUT, payload)
        with self._send_lock:
            try:
                self._sock.sendall(data)
            except OSError:
                pass


def pack_mouse_move(x: int, y: int) -> bytes:
    return struct.pack(">Bii", 1, int(x), int(y))


def pack_mouse_click(button: int, down: bool, x: int, y: int) -> bytes:
    return struct.pack(">BBBii", 2, button, 1 if down else 0, int(x), int(y))


def pack_mouse_wheel(delta: int) -> bytes:
    return struct.pack(">Bi", 3, int(delta))


def pack_key(vk: int, down: bool) -> bytes:
    return struct.pack(">BHB", 4, int(vk) & 0xFFFF, 1 if down else 0)
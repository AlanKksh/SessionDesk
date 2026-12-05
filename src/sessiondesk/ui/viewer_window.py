from PySide6.QtCore import QObject, QPoint, Qt, QEvent
from PySide6.QtGui import QKeyEvent, QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QLabel, QMainWindow, QVBoxLayout, QWidget

from sessiondesk.client_session import (
    RemoteClient,
    pack_key,
    pack_mouse_click,
    pack_mouse_move,
    pack_mouse_wheel,
)


class _RemoteInputFilter(QObject):
    def __init__(self, window: "ViewerWindow"):
        super().__init__()
        self._window = window

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.MouseMove:
            self._window._handle_mouse_move(event)
            return False
        if event.type() == QEvent.Type.MouseButtonPress:
            self._window._handle_mouse_press(event)
            return False
        if event.type() == QEvent.Type.MouseButtonRelease:
            self._window._handle_mouse_release(event)
            return False
        if event.type() == QEvent.Type.Wheel:
            self._window._handle_wheel(event)
            return False
        return False


class ViewerWindow(QMainWindow):
    def __init__(self, client: RemoteClient):
        super().__init__()
        self._client = client
        self._remote_w = 1
        self._remote_h = 1
        self._scale_x = 1.0
        self._scale_y = 1.0
        self.setWindowTitle("SessionDesk - Controle remoto")
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        self._label = QLabel()
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label.setStyleSheet("background-color: #1a1a1a;")
        self._label.setMouseTracking(True)
        self._label.installEventFilter(_RemoteInputFilter(self))
        layout.addWidget(self._label)
        self.setCentralWidget(central)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        client.frame_ready.connect(self._on_frame)
        client.connected.connect(self._on_connected)
        client.disconnected.connect(self._on_disconnected)

    def _on_connected(self, w: int, h: int) -> None:
        self._remote_w = max(1, w)
        self._remote_h = max(1, h)

    def _on_disconnected(self, reason: str) -> None:
        self.setWindowTitle(f"SessionDesk - Desconectado ({reason})")

    def _on_frame(self, pix) -> None:
        self._label.setPixmap(pix)
        pw = max(1, pix.width())
        ph = max(1, pix.height())
        self._scale_x = self._remote_w / float(pw)
        self._scale_y = self._remote_h / float(ph)

    def _map_pos(self, pos: QPoint) -> tuple[int, int]:
        pix = self._label.pixmap()
        if not pix:
            return -1, -1
        lw = self._label.width()
        lh = self._label.height()
        pw = pix.width()
        ph = pix.height()
        ox = (lw - pw) // 2
        oy = (lh - ph) // 2
        x = int(pos.x()) - ox
        y = int(pos.y()) - oy
        if x < 0 or y < 0 or x >= pw or y >= ph:
            return -1, -1
        rx = int(x * self._scale_x)
        ry = int(y * self._scale_y)
        return rx, ry

    def _handle_mouse_move(self, event: QMouseEvent) -> None:
        x, y = self._map_pos(event.position().toPoint())
        if x >= 0:
            self._client.send_input(pack_mouse_move(x, y))

    def _handle_mouse_press(self, event: QMouseEvent) -> None:
        btn = {Qt.MouseButton.LeftButton: 0, Qt.MouseButton.RightButton: 1, Qt.MouseButton.MiddleButton: 2}.get(
            event.button(), 0
        )
        x, y = self._map_pos(event.position().toPoint())
        if x >= 0:
            self._client.send_input(pack_mouse_click(btn, True, x, y))

    def _handle_mouse_release(self, event: QMouseEvent) -> None:
        btn = {Qt.MouseButton.LeftButton: 0, Qt.MouseButton.RightButton: 1, Qt.MouseButton.MiddleButton: 2}.get(
            event.button(), 0
        )
        x, y = self._map_pos(event.position().toPoint())
        if x >= 0:
            self._client.send_input(pack_mouse_click(btn, False, x, y))

    def _handle_wheel(self, event: QWheelEvent) -> None:
        self._client.send_input(pack_mouse_wheel(event.angleDelta().y()))

    def keyPressEvent(self, event: QKeyEvent) -> None:
        vk = event.nativeVirtualKey()
        if vk:
            self._client.send_input(pack_key(vk, True))

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        vk = event.nativeVirtualKey()
        if vk:
            self._client.send_input(pack_key(vk, False))

    def closeEvent(self, event) -> None:
        self._client.stop()
        super().closeEvent(event)
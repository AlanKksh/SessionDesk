"""Desktop shell: the React UI in a real app window (WebView2) + tray icon.

Closing the window only hides it: the program keeps running in the tray so this
Windows user stays reachable (like AnyDesk). "Sair" in the tray really quits.
"""
import sys
import threading
from pathlib import Path
from typing import Callable, Optional

APP_TITLE = "SessionDesk"


def resource(relative: str) -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / relative  # type: ignore[attr-defined]
    return Path(__file__).resolve().parents[2] / relative


class DesktopApp:
    def __init__(self, url: str, start_hidden: bool, on_quit: Callable[[], None]):
        self._url = url
        self._start_hidden = start_hidden
        self._on_quit = on_quit
        self._quitting = False
        self._window = None
        self._tray = None
        self._visible = not start_hidden

    # ---- window -------------------------------------------------------
    def show(self) -> None:
        w = self._window
        if not w:
            return
        try:
            w.show()
            w.restore()
            self._visible = True
        except Exception:
            pass

    def hide(self) -> None:
        if self._window:
            try:
                self._window.hide()
                self._visible = False
            except Exception:
                pass

    def _on_closing(self) -> Optional[bool]:
        if self._quitting:
            return None
        # Hide instead of closing: keep accepting connections.
        threading.Thread(target=self.hide, daemon=True).start()
        return False  # cancel the close

    def quit(self) -> None:
        self._quitting = True
        try:
            if self._tray:
                self._tray.stop()
        except Exception:
            pass
        try:
            if self._window:
                self._window.destroy()
        except Exception:
            pass
        self._on_quit()

    def toggle_fullscreen(self) -> bool:
        """Real full screen for the window (used by the remote viewer)."""
        try:
            if self._window:
                self._window.toggle_fullscreen()
                return True
        except Exception:
            pass
        return False

    def notify(self, title: str, message: str) -> None:
        """Balloon near the clock (e.g. "Fulano connected to this session")."""
        try:
            if self._tray:
                self._tray.notify(message, title)
        except Exception:
            pass

    # ---- tray ---------------------------------------------------------
    def _start_tray(self) -> None:
        try:
            import pystray
            from PIL import Image

            img = Image.open(resource("assets/icon.png"))
            menu = pystray.Menu(
                pystray.MenuItem("Abrir SessionDesk", lambda *_: self.show(), default=True),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Sair (parar de aceitar conexões)", lambda *_: self.quit()),
            )
            self._tray = pystray.Icon("SessionDesk", img, APP_TITLE, menu)
            self._tray.run_detached()
        except Exception:
            self._tray = None  # no tray: closing the window will then really quit

    # ---- main loop (must run on the main thread) ----------------------
    def run(self) -> None:
        import os

        # Keep the remote sessions live while this window is behind other windows or
        # minimized (WebView2 would otherwise slow down or pause the page).
        os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
            "--disable-features=ElasticOverscroll,CalculateNativeWinOcclusion "
            "--disable-background-timer-throttling "
            "--disable-renderer-backgrounding "
            "--disable-backgrounding-occluded-windows"
        )
        import webview

        self._start_tray()
        self._window = webview.create_window(
            APP_TITLE,
            self._url,
            width=1280,
            height=820,
            min_size=(900, 600),
            hidden=self._start_hidden,
            background_color="#1e1e1e",
            text_select=False,
        )
        if self._tray:
            self._window.events.closing += self._on_closing
        webview.start(private_mode=True, gui="edgechromium")
        if not self._quitting:
            self._quitting = True
            self.quit()

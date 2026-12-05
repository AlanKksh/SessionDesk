import sys

from PySide6.QtWidgets import QApplication

from sessiondesk.ui.main_window import MainWindow
from sessiondesk.ui.styles import MAIN_STYLE


def run() -> int:
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(MAIN_STYLE)
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(run())
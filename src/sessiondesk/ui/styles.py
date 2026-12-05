MAIN_STYLE = """
QMainWindow, QWidget {
    background-color: #2b2b2b;
    color: #e8e8e8;
    font-family: "Segoe UI", sans-serif;
    font-size: 13px;
}
QLineEdit, QSpinBox {
    background-color: #3a3a3a;
    border: 1px solid #555;
    border-radius: 4px;
    padding: 6px 8px;
    color: #fff;
}
QPushButton {
    background-color: #e84c3d;
    border: none;
    border-radius: 4px;
    padding: 8px 16px;
    color: white;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #ff5f50;
}
QPushButton#secondary {
    background-color: #444;
}
QPushButton#secondary:hover {
    background-color: #555;
}
QLabel#deviceId {
    font-size: 28px;
    font-weight: 600;
    letter-spacing: 2px;
}
QLabel#sectionTitle {
    font-size: 11px;
    color: #aaa;
}
QFrame#sessionCard {
    background-color: #353535;
    border-radius: 6px;
    border: 1px solid #444;
}
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLineEdit,
    QSpinBox,
)

from sessiondesk.config_store import SavedConnection, normalize_peer_id


class SaveConnectionDialog(QDialog):
    def __init__(self, host: str, port: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Salvar sessão remota")
        form = QFormLayout(self)
        self._name = QLineEdit()
        self._peer_id = QLineEdit()
        self._peer_id.setPlaceholderText("ID de 9 dígitos do amigo")
        self._host = QLineEdit(host)
        self._port = QSpinBox()
        self._port.setRange(1, 65535)
        self._port.setValue(port)
        self._password = QLineEdit()
        self._password.setEchoMode(QLineEdit.EchoMode.Password)
        self._auto = QCheckBox("Login automático nesta conexão")
        form.addRow("Nome", self._name)
        form.addRow("ID remoto", self._peer_id)
        form.addRow("Host / IP", self._host)
        form.addRow("Porta", self._port)
        form.addRow("Senha", self._password)
        form.addRow("", self._auto)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def to_connection(self) -> SavedConnection | None:
        host = self._host.text().strip()
        if not host:
            return None
        conn = SavedConnection(
            name=self._name.text().strip() or host,
            host=host,
            port=self._port.value(),
            peer_id=normalize_peer_id(self._peer_id.text().strip()),
            auto_login=self._auto.isChecked(),
        )
        conn.ensure_id()
        conn.set_password_plain(self._password.text())
        return conn
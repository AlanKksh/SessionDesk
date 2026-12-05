import re
import socket
from typing import Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from sessiondesk import autostart
from sessiondesk.client_session import RemoteClient
from sessiondesk.config_store import (
    AppConfig,
    find_saved_by_peer_id,
    format_id_display,
    load_config,
    normalize_peer_id,
    save_config,
)
from sessiondesk.host_server import HostServer
from sessiondesk.reachability import probe_online
from sessiondesk.ui.save_connection_dialog import SaveConnectionDialog
from sessiondesk.ui.styles import MAIN_STYLE
from sessiondesk.ui.viewer_window import ViewerWindow


class SettingsDialog(QDialog):
    def __init__(self, cfg: AppConfig, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Configuração desta sessão Windows")
        self._cfg = cfg
        form = QFormLayout(self)
        self._name = QLineEdit(cfg.display_name)
        self._port = QSpinBox()
        self._port.setRange(1024, 65535)
        self._port.setValue(cfg.listen_port)
        self._password = QLineEdit(cfg.password)
        self._password.setEchoMode(QLineEdit.EchoMode.Password)
        self._allow = QCheckBox("Programa aberto para conexões")
        self._allow.setChecked(cfg.allow_incoming)
        self._unattended = QCheckBox("Acesso remoto com senha (estilo AnyDesk)")
        self._unattended.setChecked(cfg.unattended_access)
        self._autostart = QCheckBox("Iniciar automaticamente com o Windows neste usuário")
        self._autostart.setChecked(cfg.autostart)
        form.addRow("Nome desta sessão", self._name)
        form.addRow("Porta exclusiva deste usuário", self._port)
        form.addRow("Senha desta sessão", self._password)
        form.addRow("", self._allow)
        form.addRow("", self._unattended)
        form.addRow("", self._autostart)
        regen = QPushButton("Gerar novo ID desta sessão")
        regen.clicked.connect(self._regen_id)
        form.addRow("", regen)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _regen_id(self) -> None:
        self._cfg.regenerate_identity()
        QMessageBox.information(
            self,
            "Novo ID",
            "Um novo ID foi gerado para esta sessão. Salve as configurações para manter.",
        )

    def apply(self) -> AppConfig:
        self._cfg.display_name = self._name.text().strip() or self._cfg.display_name
        self._cfg.listen_port = self._port.value()
        pwd = self._password.text().strip()
        if pwd:
            self._cfg.password = pwd
        self._cfg.allow_incoming = self._allow.isChecked()
        self._cfg.unattended_access = self._unattended.isChecked()
        self._cfg.autostart = self._autostart.isChecked()
        return self._cfg


class SessionCard(QFrame):
    def __init__(
        self,
        name: str,
        peer_id: str,
        host: str,
        port: int,
        online: bool,
        auto_login: bool,
        on_connect,
        on_rename,
    ):
        super().__init__()
        self.setObjectName("sessionCard")
        self.setMinimumSize(200, 130)
        layout = QVBoxLayout(self)
        color = "#3ddc84" if online else "#c0392b"
        title = QLabel(name)
        title.setTextFormat(Qt.TextFormat.RichText)
        title.setText(f'<span style="color:{color};">&#9679;</span> {name}')
        title.setWordWrap(True)
        sub = QLabel(peer_id if peer_id else f"{host}:{port}")
        sub.setStyleSheet("color: #aaa; font-size: 11px;")
        if auto_login:
            sub.setText(sub.text() + " · login automático")
        layout.addWidget(title)
        layout.addWidget(sub)
        layout.addStretch()
        row = QHBoxLayout()
        btn_conn = QPushButton("Conectar")
        btn_conn.setObjectName("secondary")
        btn_conn.clicked.connect(on_connect)
        btn_menu = QPushButton("Renomear")
        btn_menu.setObjectName("secondary")
        btn_menu.clicked.connect(on_rename)
        row.addWidget(btn_conn)
        row.addWidget(btn_menu)
        layout.addLayout(row)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("SessionDesk")
        self.resize(980, 680)
        self.setStyleSheet(MAIN_STYLE)
        self._cfg = load_config()
        self._host: Optional[HostServer] = None
        self._viewers: list[ViewerWindow] = []
        root = QWidget()
        self.setCentralWidget(root)
        main = QVBoxLayout(root)
        main.setSpacing(16)
        main.setContentsMargins(24, 20, 24, 20)

        header = QVBoxLayout()
        lbl_small = QLabel("Este dispositivo · esta sessão do Windows")
        lbl_small.setObjectName("sectionTitle")
        self._id_label = QLabel(format_id_display(self._cfg.connection_id()))
        self._id_label.setObjectName("deviceId")
        self._meta_label = QLabel()
        self._meta_label.setStyleSheet("color: #aaa;")
        header.addWidget(lbl_small, alignment=Qt.AlignmentFlag.AlignHCenter)
        header.addWidget(self._id_label, alignment=Qt.AlignmentFlag.AlignHCenter)
        header.addWidget(self._meta_label, alignment=Qt.AlignmentFlag.AlignHCenter)
        main.addLayout(header)

        top_actions = QHBoxLayout()
        self._btn_settings = QPushButton("Porta, senha e ID")
        self._btn_settings.setObjectName("secondary")
        self._btn_settings.clicked.connect(self._open_settings)
        self._clients_label = QLabel("Conectados agora: 0")
        self._clients_label.setStyleSheet("color: #aaa;")
        top_actions.addWidget(self._clients_label)
        top_actions.addStretch()
        top_actions.addWidget(self._btn_settings)
        main.addLayout(top_actions)

        connect_box = QFrame()
        connect_box.setStyleSheet("QFrame { background: #333; border-radius: 8px; }")
        conn_outer = QVBoxLayout(connect_box)
        conn_layout = QHBoxLayout()
        self._remote_target = QLineEdit()
        self._remote_target.setPlaceholderText("ID remoto (9 dígitos) ou IP do PC")
        self._remote_port = QSpinBox()
        self._remote_port.setRange(1, 65535)
        self._remote_port.setValue(47800)
        self._remote_pwd = QLineEdit()
        self._remote_pwd.setPlaceholderText("Senha")
        self._remote_pwd.setEchoMode(QLineEdit.EchoMode.Password)
        self._auto_login = QCheckBox("Login automático")
        btn_go = QPushButton("Conectar")
        btn_go.clicked.connect(self._connect_remote)
        conn_layout.addWidget(QLabel("Conectar"))
        conn_layout.addWidget(self._remote_target, 2)
        conn_layout.addWidget(QLabel("Porta"))
        conn_layout.addWidget(self._remote_port)
        conn_layout.addWidget(self._remote_pwd, 1)
        conn_layout.addWidget(btn_go)
        conn_outer.addLayout(conn_layout)
        conn_outer.addWidget(self._auto_login)
        main.addWidget(connect_box)

        hint = QLabel(
            "Cada usuário do Windows usa ID, porta e senha próprios. "
            "Vários operadores podem entrar na mesma sessão sem derrubar os outros."
        )
        hint.setStyleSheet("color: #888; font-size: 11px;")
        hint.setWordWrap(True)
        main.addWidget(hint)

        main.addWidget(QLabel("Sessões salvas"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea { border: none; }")
        self._cards_host = QWidget()
        self._cards_grid = QGridLayout(self._cards_host)
        self._cards_grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        scroll.setWidget(self._cards_host)
        main.addWidget(scroll, 1)

        save_row = QHBoxLayout()
        btn_add = QPushButton("Salvar conexão")
        btn_add.setObjectName("secondary")
        btn_add.clicked.connect(self._save_current)
        save_row.addWidget(btn_add)
        save_row.addStretch()
        main.addLayout(save_row)

        self._status_timer = QTimer(self)
        self._status_timer.setInterval(4000)
        self._status_timer.timeout.connect(self._refresh_cards)
        self._status_timer.start()

        self._refresh_meta()
        self._restart_host()
        self._refresh_cards()
        autostart.set_autostart(self._cfg.autostart)
        QTimer.singleShot(600, self._auto_connect_saved)

    def _on_client_count(self, count: int) -> None:
        self._clients_label.setText(f"Conectados agora: {count}")

    def _local_ips_hint(self) -> str:
        parts = []
        try:
            parts.append(socket.gethostname())
        except OSError:
            pass
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            parts.append(s.getsockname()[0])
            s.close()
        except OSError:
            pass
        return " · ".join(parts) if parts else ""

    def _refresh_meta(self) -> None:
        if self._cfg.allow_incoming and self._cfg.unattended_access:
            state = "aceitando conexões"
        elif self._cfg.allow_incoming:
            state = "aceitando (configure senha)"
        else:
            state = "bloqueado"
        ips = self._local_ips_hint()
        self._meta_label.setText(
            f"{self._cfg.display_name} · porta {self._cfg.listen_port} · {state}"
            + (f" · {ips}" if ips else "")
        )
        self._id_label.setText(format_id_display(self._cfg.connection_id()))

    def _restart_host(self) -> None:
        if self._host:
            self._host.stop()
            self._host = None
        if self._cfg.allow_incoming:
            self._host = HostServer(
                self._cfg.listen_port,
                self._cfg.password,
                on_client_count=self._on_client_count,
            )
            try:
                self._host.start()
            except OSError as e:
                QMessageBox.warning(
                    self,
                    "Porta em uso",
                    f"Não foi possível abrir a porta {self._cfg.listen_port}.\n{e}\n"
                    "Defina portas diferentes para cada usuário do Windows.",
                )

    def _open_settings(self) -> None:
        dlg = SettingsDialog(self._cfg, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self._cfg = dlg.apply()
        save_config(self._cfg)
        self._restart_host()
        autostart.set_autostart(self._cfg.autostart)
        self._refresh_meta()

    def _parse_target(self, text: str) -> tuple[str, int, Optional[SavedConnection]]:
        stripped = text.strip()
        digits = re.sub(r"\D", "", stripped)
        if len(digits) == 9:
            saved = find_saved_by_peer_id(self._cfg, digits)
            if saved:
                return saved.host, saved.port, saved
        if stripped:
            return stripped, self._remote_port.value(), None
        return "", self._remote_port.value(), None

    def _start_session(self, host: str, port: int, password: str) -> None:
        client = RemoteClient(host, port, password)
        viewer = ViewerWindow(client)
        viewer.show()
        self._viewers.append(viewer)
        client.connect_and_run()

    def _connect_remote(self) -> None:
        raw = self._remote_target.text().strip()
        digits = re.sub(r"\D", "", raw)
        if len(digits) == 9 and not find_saved_by_peer_id(self._cfg, digits):
            QMessageBox.information(
                self,
                "SessionDesk",
                "ID não cadastrado. Salve a conexão com IP, porta, ID e senha do seu amigo.",
            )
            return
        host, port, saved = self._parse_target(raw)
        if not host:
            QMessageBox.information(self, "SessionDesk", "Informe o ID (9 dígitos) ou IP.")
            return
        if saved:
            port = saved.port
        pwd = self._remote_pwd.text()
        if not pwd and saved:
            pwd = saved.password_plain()
        if not pwd:
            QMessageBox.information(self, "SessionDesk", "Informe a senha.")
            return
        self._start_session(host, port, pwd)

    def _save_current(self) -> None:
        host, port, _ = self._parse_target(self._remote_target.text())
        if not host:
            QMessageBox.information(self, "SessionDesk", "Informe destino antes de salvar.")
            return
        dlg = SaveConnectionDialog(host, port if port else self._remote_port.value(), self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        entry = dlg.to_connection()
        if not entry:
            return
        if not entry.stored_password:
            entry.set_password_plain(self._remote_pwd.text())
        for c in self._cfg.saved_connections:
            pid = normalize_peer_id(c.peer_id)
            ep = normalize_peer_id(entry.peer_id)
            if ep and pid == ep:
                QMessageBox.information(self, "SessionDesk", "Este ID já está salvo.")
                return
        self._cfg.saved_connections.append(entry)
        save_config(self._cfg)
        self._refresh_cards()

    def _refresh_cards(self) -> None:
        while self._cards_grid.count():
            item = self._cards_grid.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()
        col_count = 4
        for i, conn in enumerate(self._cfg.saved_connections):
            online = probe_online(conn.host, conn.port)

            def make_rename(c=conn):
                return lambda: self._rename_connection(c)

            def make_connect(c=conn):
                return lambda: self._connect_saved(c)

            card = SessionCard(
                conn.name,
                format_id_display(conn.peer_id) if conn.peer_id else "",
                conn.host,
                conn.port,
                online,
                conn.auto_login,
                make_connect(),
                make_rename(),
            )
            row, col = divmod(i, col_count)
            self._cards_grid.addWidget(card, row, col)

    def _rename_connection(self, conn) -> None:
        from PySide6.QtWidgets import QInputDialog

        name, ok = QInputDialog.getText(self, "Renomear", "Nome:", text=conn.name)
        if ok and name.strip():
            conn.name = name.strip()
            save_config(self._cfg)
            self._refresh_cards()

    def _connect_saved(self, conn) -> None:
        pwd = conn.password_plain()
        if not pwd:
            from PySide6.QtWidgets import QInputDialog

            pwd, ok = QInputDialog.getText(
                self,
                "Senha",
                f"Senha para {conn.name}",
                echo=QLineEdit.EchoMode.Password,
            )
            if not ok:
                return
        self._start_session(conn.host, conn.port, pwd)

    def _auto_connect_saved(self) -> None:
        if not self._auto_login.isChecked():
            return
        for conn in self._cfg.saved_connections:
            if conn.auto_login and conn.password_plain():
                self._start_session(conn.host, conn.port, conn.password_plain())
                break

    def closeEvent(self, event) -> None:
        if self._host:
            self._host.stop()
        for v in self._viewers:
            v.close()
        super().closeEvent(event)
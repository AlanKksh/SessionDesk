import base64
import json
import os
import threading
import hashlib
import secrets
import uuid
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

from sessiondesk.paths import config_path

ID_LEN = 11  # 11 digits: much harder to hit someone's ID by chance (password still required)


def _encode_secret(value: str) -> str:
    if not value:
        return ""
    return base64.urlsafe_b64encode(value.encode("utf-8")).decode("ascii")


def _decode_secret(value: str) -> str:
    if not value:
        return ""
    try:
        return base64.urlsafe_b64decode(value.encode("ascii")).decode("utf-8")
    except (ValueError, UnicodeError):
        return ""


@dataclass
class SavedConnection:
    name: str
    host: str
    port: int
    peer_id: str = ""
    id: str = ""
    auto_login: bool = False
    stored_password: str = ""
    favorite: bool = False
    group: str = ""  # folder in "Meus PCs" ("" = no folder)

    def ensure_id(self) -> None:
        if not self.id:
            self.id = secrets.token_hex(8)

    def password_plain(self) -> str:
        return _decode_secret(self.stored_password)

    def set_password_plain(self, value: str) -> None:
        self.stored_password = _encode_secret(value.strip())


@dataclass
class VisitorRecord:
    client_name: str
    address: str
    client_id: str
    connected_at: str
    disconnected_at: str = ""


@dataclass
class AppConfig:
    listen_port: int = 47800
    password: str = ""
    display_name: str = ""
    operator_name: str = ""
    allow_incoming: bool = True
    unattended_access: bool = True
    autostart: bool = False
    machine_key: str = ""
    peer_id: str = ""  # fixed once created: survives restarts, port changes and user renames
    ui_port: int = 0
    ui_token: str = ""
    relay_server: str = ""
    relay_key: str = ""
    auth_salt: str = ""  # hex; new salt whenever the access password changes
    default_control: bool = True  # new visitors may use mouse/keyboard
    # visitor id -> {"nickname","last_name","token_hash","control","blocked","first_seen","last_seen"}
    visitors: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    # profile of the person who installed SessionDesk in this Windows user
    profile_done: bool = False
    profile_role: str = ""  # setor / função
    profile_contact: str = ""  # telefone ou e-mail (opcional)
    # connections made recently, saved or not: [{key, peer_id, host, port, name, last_at, conn_id}]
    recent_sessions: List[Dict[str, Any]] = field(default_factory=list)
    # account on OUR server (created by the admin); only logged-in accounts use the network
    account_user: str = ""
    account_name: str = ""
    account_token: str = ""
    account_admin: bool = False
    account_must_change: bool = False
    account_fixed: bool = False  # notebook user's fixed account: short session password allowed
    relay_fingerprint: str = ""  # pinned TLS certificate of the server
    allow_direct: bool = False  # direct IP:port access without account (off = safer)
    agent_enabled: bool = False  # local assistant channel (named pipe), off by default
    admin_access: bool = False  # owner allows admin windows / UAC / lock screen (needs the service)
    saved_connections: List[SavedConnection] = field(default_factory=list)
    visitor_history: List[VisitorRecord] = field(default_factory=list)

    def ensure_defaults(self) -> None:
        if not self.machine_key:
            self.machine_key = str(uuid.uuid4())
        if not self.ui_token:
            self.ui_token = secrets.token_urlsafe(24)
        if not self.relay_key:
            self.relay_key = secrets.token_urlsafe(32)
        if not self.auth_salt:
            self.auth_salt = secrets.token_hex(16)
        if not self.password:
            self.password = secrets.token_urlsafe(12)
        if not self.display_name:
            import getpass

            self.display_name = getpass.getuser()
        if not self.operator_name:
            self.operator_name = self.display_name

    def connection_id(self) -> str:
        if self.peer_id:
            return self.peer_id
        return self._derive_id()

    def _derive_id(self) -> str:
        import getpass

        user = getpass.getuser()
        raw = f"{self.machine_key}:{user}:{self.listen_port}".encode("utf-8")
        digest = hashlib.sha256(raw).digest()
        num = int.from_bytes(digest[:8], "big") % (10**ID_LEN)
        if num < 10 ** (ID_LEN - 1):
            num += 10 ** (ID_LEN - 1)  # never starts with 0 (easier to read/dictate)
        return str(num)

    def set_password(self, value: str) -> None:
        self.password = value
        self.auth_salt = secrets.token_hex(16)

    def visitor_token(self) -> str:
        """Secret proof of THIS install's identity when visiting other PCs."""
        import hmac

        return hmac.new(self.relay_key.encode(), b"sessiondesk-visitor", hashlib.sha256).hexdigest()

    def regenerate_identity(self) -> None:
        self.machine_key = str(uuid.uuid4())
        self.relay_key = secrets.token_urlsafe(32)
        self.peer_id = self._derive_id()


def append_visitor(cfg: AppConfig, record: VisitorRecord, max_items: int = 80) -> None:
    cfg.visitor_history.insert(0, record)
    cfg.visitor_history = cfg.visitor_history[:max_items]
    save_config(cfg)


def normalize_peer_id(value: str) -> str:
    digits = "".join(ch for ch in value if ch.isdigit())
    return digits[:ID_LEN].zfill(ID_LEN) if digits else ""


def find_saved_by_peer_id(cfg: AppConfig, peer_id: str) -> Optional[SavedConnection]:
    target = normalize_peer_id(peer_id)
    if not target:
        return None
    for item in cfg.saved_connections:
        if normalize_peer_id(item.peer_id) == target:
            return item
    return None


def _conn_from_dict(d: dict) -> SavedConnection:
    conn = SavedConnection(
        name=d.get("name", ""),
        host=d.get("host", ""),
        port=int(d.get("port", 0)),
        peer_id=d.get("peer_id", ""),
        id=d.get("id", ""),
        auto_login=bool(d.get("auto_login", False)),
        stored_password=d.get("stored_password", ""),
        favorite=bool(d.get("favorite", False)),
        group=str(d.get("group", "") or "")[:60],
    )
    if not conn.stored_password and d.get("password_plain"):
        conn.set_password_plain(d.get("password_plain", ""))
    return conn


def load_config() -> AppConfig:
    path = config_path()
    data = _read_json(path)
    if data is None:
        # Main file missing or damaged (e.g. power cut while saving): use the last good copy,
        # so the ID, password, profile and visitor permissions are never lost.
        data = _read_json(str(path) + ".bak") or {}
    visitors = [
        VisitorRecord(
            client_name=v.get("client_name", ""),
            address=v.get("address", ""),
            client_id=v.get("client_id", ""),
            connected_at=v.get("connected_at", ""),
            disconnected_at=v.get("disconnected_at", ""),
        )
        for v in data.get("visitor_history", [])
    ]
    first_run = "listen_port" not in data
    cfg = AppConfig(
        listen_port=int(data.get("listen_port", 47800)),
        password=data.get("password", ""),
        display_name=data.get("display_name", ""),
        operator_name=data.get("operator_name", ""),
        allow_incoming=bool(data.get("allow_incoming", True)),
        unattended_access=bool(data.get("unattended_access", True)),
        autostart=bool(data.get("autostart", False)),
        machine_key=data.get("machine_key", ""),
        ui_port=int(data.get("ui_port", 0)),
        ui_token=data.get("ui_token", ""),
        relay_server=data.get("relay_server", ""),
        relay_key=data.get("relay_key", ""),
        auth_salt=data.get("auth_salt", ""),
        default_control=bool(data.get("default_control", True)),
        visitors=dict(data.get("visitors", {})),
        profile_done=bool(data.get("profile_done", False)),
        profile_role=data.get("profile_role", ""),
        profile_contact=data.get("profile_contact", ""),
        recent_sessions=list(data.get("recent_sessions", [])),
        account_user=data.get("account_user", ""),
        account_name=data.get("account_name", ""),
        account_token=data.get("account_token", ""),
        account_admin=bool(data.get("account_admin", False)),
        account_must_change=bool(data.get("account_must_change", False)),
        account_fixed=bool(data.get("account_fixed", False)),
        relay_fingerprint=data.get("relay_fingerprint", ""),
        allow_direct=bool(data.get("allow_direct", False)),
        agent_enabled=bool(data.get("agent_enabled", False)),
        admin_access=bool(data.get("admin_access", False)),
        saved_connections=[_conn_from_dict(c) for c in data.get("saved_connections", [])],
        visitor_history=visitors,
    )
    changed = False
    from sessiondesk import server_config

    if not cfg.relay_server and server_config.DEFAULT_RELAY:
        cfg.relay_server = server_config.DEFAULT_RELAY
        changed = True
    if server_config.DEFAULT_FINGERPRINT and cfg.relay_server == server_config.DEFAULT_RELAY:
        if cfg.relay_fingerprint != server_config.DEFAULT_FINGERPRINT.lower():
            cfg.relay_fingerprint = server_config.DEFAULT_FINGERPRINT.lower()
            changed = True
    if first_run:
        # Each Windows user gets their own free port, so several users on the
        # same notebook can run the program at the same time.
        from sessiondesk.netutil import find_free_port

        try:
            cfg.listen_port = find_free_port(47800)
        except OSError:
            pass
        changed = True
    def snapshot() -> tuple:
        return (
            cfg.machine_key, cfg.password, cfg.display_name, cfg.operator_name,
            cfg.ui_token, cfg.relay_key, cfg.auth_salt,
        )

    before = snapshot()
    cfg.ensure_defaults()
    if not cfg.peer_id:
        cfg.peer_id = cfg.connection_id()  # existing installs keep the same ID they already had
        changed = True
    if changed or before != snapshot():
        # Persist generated identity/password so ID and password survive restarts.
        save_config(cfg)
    return cfg


def save_config(cfg: AppConfig) -> None:
    for c in cfg.saved_connections:
        c.ensure_id()
    data = asdict(cfg)
    data["saved_connections"] = [asdict(c) for c in cfg.saved_connections]
    path = str(config_path())
    text = json.dumps(data, indent=2, ensure_ascii=False)
    with _save_lock:
        # Never write over the only copy: write a temp file, flush it to disk, then swap.
        # A power cut leaves either the old or the new file, never a half-written one.
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        if _read_json(path) is not None:
            try:
                os.replace(path, path + ".bak")  # last good copy
            except OSError:
                pass
        os.replace(tmp, path)


_save_lock = threading.Lock()


def _read_json(path) -> Optional[dict]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def format_id_display(nine: str) -> str:
    d = nine.replace(" ", "")[:ID_LEN].zfill(ID_LEN)
    # 11 digits -> "12 345 678 901"
    head = len(d) % 3 or 3
    groups = [d[:head]] + [d[i : i + 3] for i in range(head, len(d), 3)]
    return " ".join(groups)
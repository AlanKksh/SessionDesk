import asyncio
import json
import socket
import struct
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from sessiondesk import autostart
from datetime import datetime, timezone

from sessiondesk.config_store import (
    ID_LEN,
    AppConfig,
    SavedConnection,
    VisitorRecord,
    append_visitor,
    find_saved_by_peer_id,
    format_id_display,
    load_config,
    normalize_peer_id,
    save_config,
)
from sessiondesk.host_server import ConnectedClient, HostServer
from sessiondesk import agent_channel, sysservice
from sessiondesk.clipboard import ClipboardSync
from sessiondesk.protocol import MsgType
from sessiondesk.secure_channel import AuthError, client_handshake
from sessiondesk.updater import Updater, is_newer
from sessiondesk.paths import app_data_dir
from sessiondesk.netutil import enable_keepalive
from sessiondesk.phone_bridge import PhoneBridge
from sessiondesk.reachability import probe_online
from sessiondesk import relay_client
from sessiondesk.relay_client import RelayAgent, ServerError, open_view, query_online


_host: Optional[HostServer] = None
_relay: Optional[RelayAgent] = None
_phone: Optional[PhoneBridge] = None
_cfg: AppConfig = load_config()
_client_count = 0
_active_clients: list[dict[str, Any]] = []
on_show_window: Optional[Callable[[], None]] = None
on_toggle_fullscreen: Optional[Callable[[], bool]] = None
on_notify: Optional[Callable[[str, str], None]] = None  # (title, message) -> tray balloon
on_exit_app: Optional[Callable[[], None]] = None  # quit the whole program (used after an update)
_updater: Optional[Updater] = None
_cfg_lock = threading.RLock()  # config is changed from several threads (visitors, UI)


def _save() -> None:
    with _cfg_lock:
        save_config(_cfg)


def _fmt_id(v: str) -> str:
    return format_id_display(v) if v.isdigit() and len(v) == ID_LEN else v


def _iso_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _client_payload(client: ConnectedClient) -> dict[str, Any]:
    rec = _cfg.visitors.get(client.visitor_key, {})
    return {
        "key": client.visitor_key,
        "nickname": rec.get("nickname", ""),
        "verified": client.verified,
        "control": client.control,
        "name": client.client_name,
        "clientId": client.client_id,
        "clientIdFormatted": format_id_display(client.client_id)
        if client.client_id.isdigit() and len(client.client_id) == ID_LEN
        else client.client_id,
        "address": client.address,
        "connectedAt": datetime.fromtimestamp(client.connected_at).astimezone().isoformat(timespec="seconds"),
    }


def _on_visitor_left(client: ConnectedClient) -> None:
    record = VisitorRecord(
        client_name=client.client_name,
        address=client.address,
        client_id=client.client_id,
        connected_at=datetime.fromtimestamp(client.connected_at).astimezone().isoformat(timespec="seconds"),
        disconnected_at=_iso_now(),
    )
    with _cfg_lock:
        append_visitor(_cfg, record)


def _profile_info() -> dict[str, str]:
    return {"name": _cfg.operator_name, "session": _cfg.display_name, "role": _cfg.profile_role}


def _record_recent(peer_id: str, host: str, port: int, conn_id: str, host_info: dict) -> None:
    """'Recentes' tab: every successful connection, saved in 'Meus PCs' or not."""
    key = peer_id or f"{host}:{port}"
    name = ""
    if host_info.get("name"):
        name = host_info["name"] + (f" — {host_info['session']}" if host_info.get("session") else "")
    with _cfg_lock:
        old = next((r for r in _cfg.recent_sessions if r.get("key") == key), {})
        entry = {
            "key": key,
            "peer_id": peer_id,
            "host": host if not peer_id else "",
            "port": port if not peer_id else 0,
            "name": name or old.get("name") or (_fmt_id(peer_id) if peer_id else key),
            "role": host_info.get("role", "") or old.get("role", ""),
            "last_at": _iso_now(),
            "count": int(old.get("count", 0)) + 1,
            "conn_id": conn_id or old.get("conn_id", ""),
        }
        _cfg.recent_sessions = [entry] + [r for r in _cfg.recent_sessions if r.get("key") != key][:39]
        save_config(_cfg)


def _visitor_policy(vid: str, name: str, token: str, extra: Optional[dict] = None) -> dict[str, Any]:
    """Permissions are FIXED per visitor ID, set by the owner of this Windows user.

    The visitor's secret token is bound to its ID the first time it connects, so
    nobody can claim someone else's ID to inherit their permissions.
    """
    import hashlib
    import hmac

    token_hash = hashlib.sha256(token.encode()).hexdigest() if token else ""
    with _cfg_lock:
        account = (extra or {}).get("account", "")
        if account:
            # Visitor came through our server, which vouches for the ACCOUNT:
            # permissions follow the person (account), whatever PC they use.
            key = f"@{account}"
            rec = _cfg.visitors.get(key)
            if rec is None:
                rec = {
                    "nickname": "",
                    "control": _cfg.default_control,
                    "blocked": False,
                    "first_seen": _iso_now(),
                }
                _cfg.visitors[key] = rec
            rec["account"] = account
            rec["last_id"] = vid
            if (extra or {}).get("account_name"):
                name = extra["account_name"]
            verified = True
        else:
            rec = _cfg.visitors.get(vid)
            verified = False
            key = vid
            if rec is None:
                rec = {
                    "nickname": "",
                    "token_hash": token_hash,
                    "control": _cfg.default_control,
                    "blocked": False,
                    "first_seen": _iso_now(),
                }
                _cfg.visitors[vid] = rec
                verified = bool(token_hash)
            elif rec.get("token_hash") and token_hash and hmac.compare_digest(rec["token_hash"], token_hash):
                verified = True
            elif not rec.get("token_hash") and token_hash:
                rec["token_hash"] = token_hash
                verified = True
            else:
                # Someone using this ID without its secret: treat as a separate, unknown visitor.
                key = f"{vid}?{token_hash[:8] or 'sem-token'}"
                rec = _cfg.visitors.setdefault(
                    key,
                    {
                        "nickname": "",
                        "token_hash": token_hash,
                        "control": False,  # never inherit: view only until the owner decides
                        "blocked": False,
                        "first_seen": _iso_now(),
                        "suspect": True,
                    },
                )
        rec["last_name"] = name
        rec["last_seen"] = _iso_now()
        for k in ("role", "contact"):
            if extra and extra.get(k):
                rec[k] = extra[k]
        save_config(_cfg)
        allowed = not rec.get("blocked", False)
        control = bool(rec.get("control", True))
    if on_notify and allowed:
        label = rec.get("nickname") or name
        on_notify("SessionDesk", f"{label} ({_fmt_id(vid)}) conectou nesta sessão" + ("" if control else " — só visualização"))
    return {"allowed": allowed, "control": control, "verified": verified, "key": key}


def _on_clients_changed(clients: list[ConnectedClient]) -> None:
    global _client_count, _active_clients
    _client_count = len(clients)
    _active_clients = [_client_payload(c) for c in clients]


def _local_ips() -> list[str]:
    parts: list[str] = []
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
    return parts


def _restart_host() -> None:
    global _host, _relay, _phone
    if _phone:
        _phone.stop()
        _phone = None
    if _relay:
        _relay.stop()
        _relay = None
    if _host:
        _host.stop()
        _host = None
    if _cfg.allow_incoming:
        def on_count(n: int) -> None:
            global _client_count
            _client_count = n

        _host = HostServer(
            _cfg.listen_port,
            _cfg.password,
            bytes.fromhex(_cfg.auth_salt),
            on_client_count=on_count,
            on_clients_changed=_on_clients_changed,
            on_visitor_left=_on_visitor_left,
            policy=_visitor_policy,
            listen=_cfg.allow_direct,
        )
        _host.profile_info = _profile_info()
        _host.use_agent = _cfg.admin_access
        _host.on_peer_version = lambda v: _updater.nudge() if (_updater and is_newer(v)) else None
        _host.start()
        if _cfg.allow_direct:
            # Phone straight to this PC over Tailscale (no server). Not the direct port itself:
            # `tailscale serve` would take that port over on the Tailscale IP.
            _phone = PhoneBridge(_static_dir(), _cfg.listen_port + 1000, _host.handle_incoming)
            _phone.start()
        if _cfg.relay_server.strip():
            # Announce THIS Windows user's ID on the relay (each user has its own).
            _relay = RelayAgent(
                _cfg.relay_server,
                _cfg.connection_id(),
                _cfg.relay_key,
                _cfg.account_token,
                _host.handle_incoming,
                on_auth_lost=_account_lost,
            )
            _relay.start()


def _account_lost() -> None:
    """Token expired / password reset / account disabled: ask to log in again."""
    with _cfg_lock:
        _cfg.account_token = ""
        save_config(_cfg)


def _pin_get() -> str:
    return _cfg.relay_fingerprint


def _pin_save(fp: str) -> None:
    with _cfg_lock:
        _cfg.relay_fingerprint = fp
        save_config(_cfg)


relay_client.get_pin = _pin_get
relay_client.save_pin = _pin_save


def _min_access_len() -> int:
    """Session access password: 8+ characters, or 4+ in a notebook user's fixed account
    (the owner wants a simple code like 1234 there; the server still requires an account
    and blocks repeated wrong guesses)."""
    return 4 if _cfg.account_fixed else 8


def _account_payload() -> dict[str, Any]:
    return {
        "loggedIn": bool(_cfg.account_token),
        "user": _cfg.account_user,
        "name": _cfg.account_name,
        "admin": _cfg.account_admin,
        "mustChange": _cfg.account_must_change,
        "fixed": _cfg.account_fixed,
        "minAccessPassword": _min_access_len(),
        "server": _cfg.relay_server,
        "serverPinned": bool(_cfg.relay_fingerprint),
    }


def _store_login(r: dict) -> None:
    with _cfg_lock:
        _cfg.account_user = r.get("user", "")
        _cfg.account_name = r.get("name", "")
        _cfg.account_admin = bool(r.get("admin"))
        _cfg.account_must_change = bool(r.get("must_change"))
        _cfg.account_fixed = bool(r.get("fixed"))
        if r.get("token"):
            _cfg.account_token = r["token"]
        if not _cfg.profile_done and _cfg.account_name:
            _cfg.operator_name = _cfg.account_name
        save_config(_cfg)


def _config_signature() -> tuple:
    return (
        _cfg.listen_port,
        _cfg.allow_incoming,
        _cfg.relay_server.strip(),
        _cfg.connection_id(),
        _cfg.allow_direct,
        _cfg.account_token,
    )


def _apply_config_change(old: tuple) -> None:
    """Restart the listener only when needed, so saving settings never drops a session."""
    new = _config_signature()
    if old != new or _host is None or (_host and _host.error):
        _restart_host()
    elif _host:
        _host.update_password(_cfg.password, bytes.fromhex(_cfg.auth_salt))


def token_cookie_name() -> str:
    return f"sd_token_{_cfg.ui_port or 0}"


def _token_ok(value: Optional[str]) -> bool:
    import hmac

    return bool(value) and hmac.compare_digest(str(value), _cfg.ui_token)


_agent_pipe = agent_channel.AgentPipeServer()


def _agent_emergency_off() -> None:
    """Ctrl+Alt+F12: the agent channel goes off at once and stays off."""
    if not _agent_pipe.enabled:
        return
    _agent_pipe.set_enabled(False)
    _cfg.agent_enabled = False
    _save()
    if on_notify:
        try:
            on_notify("SessionDesk", f"Canal do assistente DESLIGADO ({agent_channel.HOTKEY_TEXT}).")
        except Exception:
            pass


def _device_payload() -> dict[str, Any]:
    cid = _cfg.connection_id()
    return {
        "id": cid,
        "idFormatted": format_id_display(cid),
        "displayName": _cfg.display_name,
        "operatorName": _cfg.operator_name,
        "port": _cfg.listen_port,
        "allowIncoming": _cfg.allow_incoming,
        "allowDirect": _cfg.allow_direct,
        "adminAccess": _cfg.admin_access,
        "agent": {
            "enabled": _agent_pipe.enabled,
            "pipe": agent_channel.pipe_name(),
            "hotkey": agent_channel.HOTKEY_TEXT,
            "error": _agent_pipe.error,
        },
        "account": _account_payload(),
        "unattendedAccess": _cfg.unattended_access,
        "autostart": _cfg.autostart,
        "hosts": _local_ips(),
        "connectedClients": _client_count,
        "hostError": _host.error if _host else "",
        "relayServer": _cfg.relay_server,
        "relayStatus": _relay.status if _relay else ("não configurado" if not _cfg.relay_server else "desligado"),
        "relayOnline": bool(_relay and _relay.online),
        "phoneUrl": _phone.url if _phone else "",
        "phoneStatus": _phone.status if _phone else "desligado",
        "defaultControl": _cfg.default_control,
        "profileDone": _cfg.profile_done,
        "profileName": _cfg.operator_name,
        "profileRole": _cfg.profile_role,
        "profileContact": _cfg.profile_contact,
        "idLength": ID_LEN,
    }


class ConfigUpdate(BaseModel):
    displayName: Optional[str] = None
    operatorName: Optional[str] = None
    listenPort: Optional[int] = Field(default=None, ge=1024, le=65535)
    password: Optional[str] = None
    allowIncoming: Optional[bool] = None
    unattendedAccess: Optional[bool] = None
    autostart: Optional[bool] = None
    relayServer: Optional[str] = None
    defaultControl: Optional[bool] = None
    allowDirect: Optional[bool] = None
    agentEnabled: Optional[bool] = None
    adminAccess: Optional[bool] = None
    regenerateId: bool = False


class LoginBody(BaseModel):
    user: str
    password: str
    server: Optional[str] = None


class ChangePasswordBody(BaseModel):
    old: str
    new: str


class IdChangeBody(BaseModel):
    password: str


class AdminBody(BaseModel):
    action: str
    user: str = ""
    name: str = ""
    password: str = ""
    admin: bool = False
    fixed: bool = False


class ProfileUpdate(BaseModel):
    name: str
    role: str = ""
    contact: str = ""
    sessionName: str = ""
    password: str = ""


class VisitorUpdate(BaseModel):
    nickname: Optional[str] = None
    control: Optional[bool] = None
    blocked: Optional[bool] = None


class ConnectionCreate(BaseModel):
    name: str
    host: str = ""
    port: int = Field(default=0, ge=0, le=65535)
    peerId: str = ""
    password: str = ""
    autoLogin: bool = False


class ConnectionUpdate(BaseModel):
    name: Optional[str] = None
    host: Optional[str] = None
    port: Optional[int] = Field(default=None, ge=0, le=65535)
    peerId: Optional[str] = None
    password: Optional[str] = None
    autoLogin: Optional[bool] = None
    favorite: Optional[bool] = None
    group: Optional[str] = None


class GroupRename(BaseModel):
    old: str
    new: str = ""


class ThumbUpload(BaseModel):
    data: str  # data:image/jpeg;base64,...


class ResolveRequest(BaseModel):
    target: str


def _use_relay(peer_id: str) -> bool:
    return bool(normalize_peer_id(peer_id) and _cfg.relay_server.strip())


def _online_ids(ids: list[str]) -> set[str]:
    return query_online(_cfg.relay_server, ids, _cfg.account_token)


def _conn_payload(c: SavedConnection, online: Optional[bool] = None) -> dict[str, Any]:
    c.ensure_id()
    pid = normalize_peer_id(c.peer_id)
    if online is None:
        if _use_relay(pid):
            online = pid in _online_ids([pid])
        else:
            online = bool(c.host and c.port) and probe_online(c.host, c.port)
    return {
        "id": c.id,
        "name": c.name,
        "host": c.host,
        "port": c.port,
        "peerId": pid,
        "peerIdFormatted": format_id_display(pid) if pid else "",
        "autoLogin": c.auto_login,
        "hasPassword": bool(c.stored_password),
        "online": online,
        "route": "servidor" if _use_relay(pid) else "direto",
        "favorite": c.favorite,
        "group": c.group,
        "thumb": _thumb_version(c.id),
    }


def _thumb_path(conn_id: str) -> Path:
    safe = "".join(ch for ch in conn_id if ch.isalnum())
    return Path(app_data_dir()) / "thumbs" / f"{safe}.jpg"


def _thumb_version(conn_id: str) -> int:
    try:
        return int(_thumb_path(conn_id).stat().st_mtime)
    except OSError:
        return 0


def _static_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "web" / "dist"
    root = Path(__file__).resolve().parents[2]
    return root / "web" / "dist"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _cfg
    _cfg = load_config()
    _restart_host()
    autostart.set_autostart(_cfg.autostart)
    global _updater

    def exit_app() -> None:
        if on_exit_app:
            on_exit_app()
        else:
            import os

            os._exit(0)

    _updater = Updater(lambda: _cfg.relay_server, lambda: _client_count > 0, exit_app)
    _updater.start_auto()
    agent_channel.start_emergency_hotkey(_agent_emergency_off)
    if _cfg.agent_enabled:
        _agent_pipe.set_enabled(True)

    stop_refresh = threading.Event()

    def refresh_account() -> None:
        # Every 6 h: picks up admin changes AND renews the login on the server
        # (it expires only after 60 days without use), so a PC left on for months
        # never needs someone to type the password again.
        while not stop_refresh.is_set():
            if _cfg.account_token and _cfg.relay_server:
                try:
                    _store_login(relay_client.whoami(_cfg.relay_server, _cfg.account_token))
                except ServerError as e:
                    if e.code == "auth":
                        _account_lost()
                except (OSError, ValueError):
                    pass  # server off (notebook shut down): keep the login, try again later
            stop_refresh.wait(6 * 3600)

    threading.Thread(target=refresh_account, name="AccountRefresh", daemon=True).start()
    yield
    stop_refresh.set()
    _updater.stop()
    _agent_pipe.set_enabled(False)
    if _host:
        _host.stop()


def create_app() -> FastAPI:
    app = FastAPI(lifespan=lifespan)

    @app.middleware("http")
    async def require_token(request: Request, call_next):
        # 127.0.0.1 is shared by every Windows user on the notebook: without this
        # key, user 2 could open user 1's panel (and see their password).
        t = request.query_params.get("t")
        if t is not None and _token_ok(t):
            resp = RedirectResponse(url=request.url.path or "/", status_code=303)
            resp.set_cookie(token_cookie_name(), _cfg.ui_token, httponly=True, samesite="strict")
            return resp
        if not _token_ok(request.cookies.get(token_cookie_name())):
            return HTMLResponse(
                "<h3>SessionDesk</h3><p>Acesso negado. Abra o SessionDesk pelo atalho do seu usuário Windows.</p>",
                status_code=403,
            )
        return await call_next(request)

    @app.post("/api/show")
    def show_window() -> dict[str, str]:
        # A second double-click on the icon asks the running instance to show itself.
        if on_show_window:
            on_show_window()
        return {"status": "ok"}

    @app.post("/api/window/fullscreen")
    def toggle_fullscreen() -> dict[str, bool]:
        # ok=False (e.g. opened in a browser): the page uses the browser's full screen.
        return {"ok": bool(on_toggle_fullscreen and on_toggle_fullscreen())}

    @app.get("/api/ping")
    def ping() -> dict[str, str]:
        return {"status": "ok", "id": _cfg.connection_id()}

    @app.get("/api/device")
    def get_device() -> dict[str, Any]:
        return _device_payload()

    @app.get("/api/admin-access")
    def admin_access_status() -> dict[str, Any]:
        st = sysservice.status()
        return {
            **st,
            "enabled": _cfg.admin_access,
            "active": bool(_host and _host.agent_active),
            "canInstall": bool(getattr(sys, "frozen", False)),
        }

    @app.post("/api/admin-access/install")
    def admin_access_install() -> dict[str, Any]:
        # Windows asks for an administrator's password (UAC) on this PC's screen.
        if not sysservice.run_elevated("--install-service"):
            raise HTTPException(400, "A instalação foi cancelada ou não é possível neste modo.")
        return {"status": "ok"}

    @app.post("/api/admin-access/uninstall")
    def admin_access_uninstall() -> dict[str, Any]:
        if not sysservice.run_elevated("--uninstall-service"):
            raise HTTPException(400, "A remoção foi cancelada.")
        return {"status": "ok"}

    @app.get("/api/config")
    def get_config() -> dict[str, Any]:
        return {
            "device": _device_payload(),
            "password": _cfg.password,
        }

    @app.put("/api/config")
    def put_config(body: ConfigUpdate) -> dict[str, Any]:
        global _cfg
        old = _config_signature()
        if body.regenerateId:
            raise HTTPException(403, "Para trocar o ID use 'Trocar ID' com a senha do administrador.")
        if body.displayName is not None:
            _cfg.display_name = body.displayName.strip() or _cfg.display_name
        if body.operatorName is not None:
            _cfg.operator_name = body.operatorName.strip() or _cfg.operator_name
        if body.listenPort is not None:
            _cfg.listen_port = body.listenPort
        if body.password is not None and body.password.strip() and body.password.strip() != _cfg.password:
            pwd = body.password.strip()
            if len(pwd) < _min_access_len():
                raise HTTPException(400, f"A senha de acesso precisa ter pelo menos {_min_access_len()} caracteres.")
            _cfg.set_password(pwd)
        if body.allowIncoming is not None:
            _cfg.allow_incoming = body.allowIncoming
        if body.unattendedAccess is not None:
            _cfg.unattended_access = body.unattendedAccess
        if body.autostart is not None:
            _cfg.autostart = body.autostart
        if body.relayServer is not None:
            _cfg.relay_server = body.relayServer.strip()
        if body.defaultControl is not None:
            _cfg.default_control = body.defaultControl
        if body.allowDirect is not None:
            _cfg.allow_direct = body.allowDirect
        if body.adminAccess is not None:
            _cfg.admin_access = body.adminAccess
            if _host:
                _host.use_agent = body.adminAccess
        if body.agentEnabled is not None:
            _cfg.agent_enabled = body.agentEnabled
            _agent_pipe.set_enabled(body.agentEnabled)
        _save()
        _apply_config_change(old)
        autostart.set_autostart(_cfg.autostart)
        return _device_payload()

    # ---- account on our server (created by the admin) ----
    def _server_call(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ServerError as e:
            raise HTTPException(400, str(e))
        except (OSError, ValueError):
            raise HTTPException(503, "Não foi possível falar com o servidor. Verifique a internet e o endereço.")

    @app.get("/api/account")
    def get_account() -> dict[str, Any]:
        return _account_payload()

    @app.post("/api/account/login")
    def account_login(body: LoginBody) -> dict[str, Any]:
        old = _config_signature()
        if body.server is not None and body.server.strip() and body.server.strip() != _cfg.relay_server:
            with _cfg_lock:
                _cfg.relay_server = body.server.strip()
                _cfg.relay_fingerprint = ""  # new server: pin it on first contact
                save_config(_cfg)
        r = _server_call(relay_client.login, _cfg.relay_server, body.user, body.password)
        _store_login(r)
        _apply_config_change(old)
        return _account_payload()

    @app.post("/api/account/change-password")
    def account_change(body: ChangePasswordBody) -> dict[str, Any]:
        if len(body.new) < 8:
            raise HTTPException(400, "A nova senha precisa ter pelo menos 8 caracteres.")
        old = _config_signature()
        r = _server_call(relay_client.change_password, _cfg.relay_server, _cfg.account_token, body.old, body.new)
        _store_login(r)
        _apply_config_change(old)
        return _account_payload()

    @app.post("/api/account/logout")
    def account_logout() -> dict[str, Any]:
        old = _config_signature()
        with _cfg_lock:
            _cfg.account_token = ""
            _cfg.account_admin = False
            _cfg.account_fixed = False
            save_config(_cfg)
        _apply_config_change(old)
        return _account_payload()

    @app.post("/api/admin")
    def admin_action(body: AdminBody) -> dict[str, Any]:
        # The server itself checks that this account is an admin.
        fields = {k: v for k, v in body.model_dump().items() if k != "action"}
        return _server_call(relay_client.admin, _cfg.relay_server, _cfg.account_token, body.action, **fields)

    # ---- the ID never changes by itself: only with the password the master chose ----
    @app.post("/api/id/change")
    def change_id(body: IdChangeBody) -> dict[str, Any]:
        if not (_cfg.account_token and _cfg.relay_server):
            raise HTTPException(400, "Entre na sua conta primeiro.")
        old = _config_signature()
        _server_call(relay_client.id_change, _cfg.relay_server, _cfg.account_token, body.password,
                     _cfg.connection_id(), _cfg.relay_key)
        with _cfg_lock:
            _cfg.regenerate_identity()
            save_config(_cfg)
        _apply_config_change(old)
        return _device_payload()

    # ---- profile of whoever installed SessionDesk in this Windows user ----
    @app.put("/api/profile")
    def put_profile(body: ProfileUpdate) -> dict[str, Any]:
        name = body.name.strip()
        if len(name) < 2:
            raise HTTPException(400, "Informe seu nome.")
        pwd = body.password.strip()
        if pwd or not _cfg.profile_done:
            if len(pwd) < _min_access_len():
                raise HTTPException(400, f"A senha de acesso precisa ter pelo menos {_min_access_len()} caracteres.")
        with _cfg_lock:
            _cfg.operator_name = name[:60]
            _cfg.profile_role = body.role.strip()[:60]
            _cfg.profile_contact = body.contact.strip()[:80]
            if body.sessionName.strip():
                _cfg.display_name = body.sessionName.strip()[:60]
            if pwd and pwd != _cfg.password:
                _cfg.set_password(pwd)
                if _host:
                    _host.update_password(_cfg.password, bytes.fromhex(_cfg.auth_salt))
            _cfg.profile_done = True
            save_config(_cfg)
        if _host:
            _host.profile_info = _profile_info()
        return _device_payload()

    # ---- recently connected (even if not saved) ----
    @app.get("/api/recent")
    def list_recent() -> list[dict[str, Any]]:
        saved_ids = {normalize_peer_id(c.peer_id): c.id for c in _cfg.saved_connections if c.peer_id}
        saved_hosts = {f"{c.host}:{c.port}": c.id for c in _cfg.saved_connections if c.host}
        out = []
        for r in list(_cfg.recent_sessions):
            pid = r.get("peer_id", "")
            saved = saved_ids.get(pid) if pid else saved_hosts.get(r.get("key", ""))
            out.append(
                {
                    "key": r.get("key", ""),
                    "peerId": pid,
                    "peerIdFormatted": _fmt_id(pid) if pid else "",
                    "host": r.get("host", ""),
                    "port": r.get("port", 0),
                    "name": r.get("name", ""),
                    "role": r.get("role", ""),
                    "lastAt": r.get("last_at", ""),
                    "count": r.get("count", 1),
                    "savedId": saved or "",
                }
            )
        return out

    @app.delete("/api/recent/{key}")
    def delete_recent(key: str) -> dict[str, str]:
        with _cfg_lock:
            _cfg.recent_sessions = [r for r in _cfg.recent_sessions if r.get("key") != key]
            save_config(_cfg)
        return {"status": "ok"}

    # ---- visitors: who connected to THIS Windows user, and what they may do ----
    @app.get("/api/visitors")
    def list_visitors() -> dict[str, Any]:
        live = {c.visitor_key: c for c in (_host.list_clients() if _host else [])}
        out = []
        with _cfg_lock:
            items = list(_cfg.visitors.items())
        for key, rec in items:
            vid = rec.get("last_id", "") if key.startswith("@") else key.split("?")[0]
            c = live.get(key)
            out.append(
                {
                    "key": key,
                    "id": vid,
                    "idFormatted": _fmt_id(vid),
                    "nickname": rec.get("nickname", ""),
                    "lastName": rec.get("last_name", ""),
                    "role": rec.get("role", ""),
                    "contact": rec.get("contact", ""),
                    "account": rec.get("account", ""),
                    "control": bool(rec.get("control", True)),
                    "blocked": bool(rec.get("blocked", False)),
                    "suspect": bool(rec.get("suspect", False)),
                    "firstSeen": rec.get("first_seen", ""),
                    "lastSeen": rec.get("last_seen", ""),
                    "online": c is not None,
                    "address": c.address if c else "",
                    "connectedAt": datetime.fromtimestamp(c.connected_at).astimezone().isoformat(timespec="seconds")
                    if c
                    else "",
                }
            )
        out.sort(key=lambda v: (not v["online"], v["lastSeen"] == "", v["lastSeen"]), reverse=False)
        online = [v for v in out if v["online"]]
        offline = sorted([v for v in out if not v["online"]], key=lambda v: v["lastSeen"], reverse=True)
        return {"defaultControl": _cfg.default_control, "visitors": online + offline}

    @app.put("/api/visitors/{key}")
    def update_visitor(key: str, body: VisitorUpdate) -> dict[str, Any]:
        with _cfg_lock:
            rec = _cfg.visitors.get(key)
            if rec is None:
                raise HTTPException(404, "Visitante não encontrado.")
            if body.nickname is not None:
                rec["nickname"] = body.nickname.strip()[:60]
            if body.control is not None:
                rec["control"] = body.control
            if body.blocked is not None:
                rec["blocked"] = body.blocked
            save_config(_cfg)
            control, blocked = bool(rec.get("control", True)), bool(rec.get("blocked", False))
        if _host and (body.control is not None or body.blocked is not None):
            _host.set_permissions(key, control, blocked)  # applies to the live session at once
        return {"status": "ok"}

    @app.post("/api/visitors/{key}/disconnect")
    def disconnect_visitor(key: str) -> dict[str, str]:
        if _host:
            _host.disconnect(key)
        return {"status": "ok"}

    @app.delete("/api/visitors/{key}")
    def forget_visitor(key: str) -> dict[str, str]:
        if _host:
            _host.disconnect(key)
        with _cfg_lock:
            _cfg.visitors.pop(key, None)
            save_config(_cfg)
        return {"status": "ok"}

    @app.get("/api/users")
    def get_users() -> dict[str, Any]:
        cid = _cfg.connection_id()
        active = _active_clients
        if _host:
            active = [_client_payload(c) for c in _host.list_clients()]
        history = [
            {
                "name": v.client_name,
                "address": v.address,
                "clientId": v.client_id,
                "connectedAt": v.connected_at,
                "disconnectedAt": v.disconnected_at,
            }
            for v in _cfg.visitor_history
        ]
        return {
            "localSession": {
                "displayName": _cfg.display_name,
                "operatorName": _cfg.operator_name,
                "id": cid,
                "idFormatted": format_id_display(cid),
                "port": _cfg.listen_port,
            },
            "active": active,
            "history": history,
        }

    @app.get("/api/connections")
    def list_connections() -> list[dict[str, Any]]:
        from concurrent.futures import ThreadPoolExecutor

        conns = list(_cfg.saved_connections)
        relay_ids = [normalize_peer_id(c.peer_id) for c in conns if _use_relay(c.peer_id)]
        online_ids = _online_ids(relay_ids) if relay_ids else set()

        def status(c: SavedConnection) -> bool:
            if _use_relay(c.peer_id):
                return normalize_peer_id(c.peer_id) in online_ids
            return bool(c.host and c.port) and probe_online(c.host, c.port)

        with ThreadPoolExecutor(max_workers=8) as pool:  # probe in parallel, not one by one
            states = list(pool.map(status, conns))
        return [_conn_payload(c, online) for c, online in zip(conns, states)]

    @app.post("/api/connections")
    def create_connection(body: ConnectionCreate) -> dict[str, Any]:
        if not body.host.strip() and not normalize_peer_id(body.peerId):
            return {"error": "Informe o ID ou o IP do PC."}
        entry = SavedConnection(
            name=body.name.strip() or body.host or format_id_display(normalize_peer_id(body.peerId)),
            host=body.host.strip(),
            port=body.port,
            peer_id=normalize_peer_id(body.peerId),
            auto_login=body.autoLogin,
        )
        entry.ensure_id()
        if body.password:
            entry.set_password_plain(body.password)
        _cfg.saved_connections.append(entry)
        save_config(_cfg)
        return _conn_payload(entry)

    @app.put("/api/connections/{conn_id}")
    def update_connection(conn_id: str, body: ConnectionUpdate) -> dict[str, Any]:
        for c in _cfg.saved_connections:
            if c.id == conn_id:
                if body.name is not None:
                    c.name = body.name.strip() or c.name
                if body.host is not None:
                    c.host = body.host.strip()
                if body.port is not None:
                    c.port = body.port
                if body.peerId is not None:
                    c.peer_id = normalize_peer_id(body.peerId)
                if body.password is not None:
                    c.set_password_plain(body.password)
                if body.autoLogin is not None:
                    c.auto_login = body.autoLogin
                if body.favorite is not None:
                    c.favorite = body.favorite
                if body.group is not None:
                    c.group = body.group.strip()[:60]
                save_config(_cfg)
                return _conn_payload(c)
        return {"error": "not_found"}

    @app.put("/api/connections/{conn_id}/thumb")
    def put_thumb(conn_id: str, body: ThumbUpload) -> dict[str, str]:
        # Last screen seen of that PC, shown on its card (like AnyDesk).
        if not any(c.id == conn_id for c in _cfg.saved_connections):
            raise HTTPException(404)
        import base64 as b64

        raw = b64.b64decode(body.data.split(",", 1)[-1])
        if len(raw) > 400_000 or not raw.startswith(bytes([0xFF, 0xD8])):
            raise HTTPException(400, "imagem inválida")
        path = _thumb_path(conn_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return {"status": "ok"}

    @app.get("/api/connections/{conn_id}/thumb")
    def get_thumb(conn_id: str) -> FileResponse:
        path = _thumb_path(conn_id)
        if not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "max-age=31536000"})

    # ---- updates ----
    @app.get("/api/update")
    def update_status() -> dict[str, Any]:
        return _updater.snapshot() if _updater else {}

    @app.post("/api/relay/retry")
    def relay_retry() -> dict[str, Any]:
        if _relay:
            _relay.retry_now()
        return {"ok": True}

    @app.post("/api/update/check")
    def update_check() -> dict[str, Any]:
        if _updater:
            _updater.check()
        return _updater.snapshot() if _updater else {}

    @app.post("/api/update")
    def update_install() -> dict[str, Any]:
        if _updater:
            _updater.start_install()
        return _updater.snapshot() if _updater else {}

    @app.post("/api/groups/rename")
    def rename_group(body: GroupRename) -> dict[str, Any]:
        """Renames a folder (new = "" undoes it: its PCs go back to no folder)."""
        old, new = body.old.strip(), body.new.strip()[:60]
        for c in _cfg.saved_connections:
            if c.group == old:
                c.group = new
        save_config(_cfg)
        return {"status": "ok"}

    @app.delete("/api/connections/{conn_id}")
    def delete_connection(conn_id: str) -> dict[str, str]:
        _cfg.saved_connections = [c for c in _cfg.saved_connections if c.id != conn_id]
        _thumb_path(conn_id).unlink(missing_ok=True)
        save_config(_cfg)
        return {"status": "ok"}

    @app.post("/api/connections/resolve")
    def resolve_target(body: ResolveRequest) -> dict[str, Any]:
        digits = "".join(ch for ch in body.target if ch.isdigit())
        if len(digits) == ID_LEN:
            found = find_saved_by_peer_id(_cfg, digits)
            if found:
                return {
                    "host": found.host,
                    "port": found.port,
                    "peerId": normalize_peer_id(found.peer_id),
                    "name": found.name,
                    "hasPassword": bool(found.stored_password),
                    "connectionId": found.id,
                }
            if _cfg.relay_server.strip():
                return {"host": "", "port": 0, "peerId": digits, "name": format_id_display(digits)}
            return {"error": "id_not_saved"}
        host = body.target.strip()
        if host:
            # "IP" or "IP:porta"
            port = 47800
            if host.count(":") == 1:
                host, p = host.split(":")
                port = int(p) if p.isdigit() else port
            for c in _cfg.saved_connections:
                if c.host == host and (c.port == port or ":" not in body.target):
                    return {"host": c.host, "port": c.port, "peerId": normalize_peer_id(c.peer_id), "name": c.name,
                            "hasPassword": bool(c.stored_password), "connectionId": c.id}
            return {"host": host, "port": port, "peerId": "", "name": f"{host}:{port}"}
        return {"error": "empty"}

    def _get_password(conn_id: str, password: str) -> str:
        if password:
            return password
        for c in _cfg.saved_connections:
            if c.id == conn_id:
                return c.password_plain()
        return ""

    @app.websocket("/ws/remote")
    async def ws_remote(websocket: WebSocket) -> None:
        if not _token_ok(websocket.cookies.get(token_cookie_name())):
            await websocket.close(code=4403)
            return
        await websocket.accept()
        loop = asyncio.get_running_loop()
        stop = threading.Event()
        sock: Optional[socket.socket] = None
        clip: Optional[ClipboardSync] = None
        agent_s: Optional[agent_channel.AgentSession] = None

        try:
            hello = await websocket.receive_text()
            params = json.loads(hello)
            host = str(params.get("host", "")).strip()
            port = int(params.get("port") or 0)
            peer_id = normalize_peer_id(str(params.get("peerId", "")))
            password = str(params.get("password", ""))
            conn_id = str(params.get("connectionId", ""))
            if conn_id:
                password = _get_password(conn_id, password)
                for c in _cfg.saved_connections:
                    if c.id == conn_id:
                        host, port = host or c.host, port or c.port
                        peer_id = peer_id or normalize_peer_id(c.peer_id)
            direct_ok = bool(host and port > 0)
            if not password or not (direct_ok or _use_relay(peer_id)):
                await websocket.send_json({"type": "error", "message": "invalid_params"})
                await websocket.close()
                return

            def open_route() -> socket.socket:
                # By ID through our relay server (works from anywhere, no router
                # setup); falls back to direct IP:port when available.
                if _use_relay(peer_id):
                    try:
                        if not _cfg.account_token:
                            raise ServerError("Entre na sua conta para conectar pelo ID.", "auth")
                        return open_view(_cfg.relay_server, peer_id, _cfg.account_token)
                    except (OSError, ValueError):
                        if not direct_ok:
                            raise
                return socket.create_connection((host, port), timeout=12.0)

            sock = await loop.run_in_executor(None, open_route)
            sock.settimeout(20.0)  # login must answer in time (relay sockets have no timeout)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            enable_keepalive(sock)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024 * 1024)
            except OSError:
                pass
            client_name = str(params.get("clientName") or _cfg.operator_name or _cfg.display_name)
            client_id = _cfg.connection_id()
            try:
                # Password never leaves this PC: both sides prove it and derive the keys.
                profile = {"role": _cfg.profile_role, "contact": _cfg.profile_contact}
                chan = await loop.run_in_executor(
                    None, client_handshake, sock, password, client_name, client_id, _cfg.visitor_token(), profile
                )
            except AuthError as e:
                await websocket.send_json({"type": "error", "message": str(e), "fatal": True, "code": e.code})
                return
            sock.settimeout(None)

            # Shared Ctrl+C / Ctrl+V: what is copied here goes to the remote PC and back.
            # (The remote PC only accepts it while this visitor may control it.)
            def clip_out(text: str) -> None:
                try:
                    chan.send(MsgType.CLIPBOARD, json.dumps({"text": text}, ensure_ascii=False).encode("utf-8"))
                except OSError:
                    pass

            try:
                clip = ClipboardSync(clip_out).start()
            except Exception:
                clip = None

            # The local assistant (if switched on) works on this same session.
            def agent_acting() -> None:
                asyncio.run_coroutine_threadsafe(websocket.send_json({"type": "agent"}), loop)

            agent_s = agent_channel.AgentSession(
                str(params.get("tabKey") or f"s{id(websocket)}"), chan, agent_acting
            )
            agent_s.name = peer_id or f"{host}:{port}"
            agent_channel.registry.add(agent_s)

            async def recv_inputs() -> None:
                while not stop.is_set():
                    try:
                        raw = await websocket.receive_text()
                        data = json.loads(raw)
                        if data.get("type") == "audio":
                            chan.send(MsgType.AUDIO_CTRL, json.dumps({"on": bool(data.get("on"))}).encode())
                            continue
                        if data.get("type") == "active":
                            agent_s.active = bool(data.get("active"))
                            continue
                        if data.get("type") == "monitor":
                            chan.send(MsgType.SELECT_MONITOR, json.dumps({"index": int(data.get("index", 0))}).encode())
                            continue
                        if data.get("type") != "input":
                            continue
                        agent_channel.note_local_input()
                        kind = data.get("kind")
                        buf = b""
                        if kind == "move":
                            buf = struct.pack(">Bii", 1, int(data["x"]), int(data["y"]))
                        elif kind == "click":
                            buf = struct.pack(
                                ">BBBii",
                                2,
                                int(data.get("button", 0)),
                                1 if data.get("down") else 0,
                                int(data["x"]),
                                int(data["y"]),
                            )
                        elif kind == "wheel":
                            buf = struct.pack(">Bi", 3, int(data.get("delta", 0)))
                        elif kind == "key":
                            buf = struct.pack(
                                ">BHB",
                                4,
                                int(data.get("vk", 0)) & 0xFFFF,
                                1 if data.get("down") else 0,
                            )
                        if buf:
                            # Sent in order from this single task (tiny writes do not block):
                            # an executor pool could reorder key down/up and mouse events.
                            chan.send(MsgType.INPUT, buf)
                    except WebSocketDisconnect:
                        stop.set()
                        break
                    except (json.JSONDecodeError, KeyError, ValueError, TypeError, struct.error):
                        continue  # one bad event must not end the session
                    except (OSError, RuntimeError):
                        stop.set()
                        break

            async def pump_frames() -> None:
                ready_sent = False
                recorded = False
                while not stop.is_set():
                    try:
                        msg_type, payload = await loop.run_in_executor(None, chan.recv)
                        if msg_type == MsgType.TILES:
                            # Changed squares only, raw bytes to the screen (no base64).
                            agent_s.on_tiles(payload)
                            await websocket.send_bytes(b"\x01" + payload)
                        elif msg_type == MsgType.AUDIO:
                            await websocket.send_bytes(b"\x02" + payload)
                        elif msg_type == MsgType.AUDIO_CTRL:
                            st = json.loads(payload.decode("utf-8")).get("status") or {}
                            await websocket.send_json(
                                {"type": "audioStatus", "device": str(st.get("device") or ""),
                                 "error": str(st.get("error") or "")}
                            )
                        elif msg_type == MsgType.SCREEN_INFO:
                            w, h, fw, fh = struct.unpack(">IIII", payload)
                            agent_s.on_screen_info(w, h, fw, fh)
                            await websocket.send_json(
                                {"type": "ready" if not ready_sent else "screen",
                                 "width": w, "height": h, "frameWidth": fw, "frameHeight": fh}
                            )
                            ready_sent = True
                        elif msg_type == MsgType.MONITORS:
                            info = json.loads(payload.decode("utf-8"))
                            await websocket.send_json(
                                {"type": "monitors", "count": int(info.get("count", 0)),
                                 "current": int(info.get("current", 0)), "sizes": info.get("sizes") or []}
                            )
                        elif msg_type == MsgType.PERMS:
                            info = json.loads(payload.decode("utf-8"))
                            host_info = info.get("host") if isinstance(info.get("host"), dict) else {}
                            agent_s.control = bool(info.get("control"))
                            if host_info:
                                agent_s.name = str(host_info.get("name") or agent_s.name)
                                agent_s.session = str(host_info.get("session") or "")
                            if not recorded:
                                recorded = True
                                await loop.run_in_executor(
                                    None, _record_recent, peer_id, host, port, conn_id, host_info
                                )
                            await websocket.send_json(
                                {"type": "perms", "control": bool(info.get("control")), "host": host_info,
                                 "notice": str(info.get("notice", ""))}
                            )
                        elif msg_type == MsgType.CLIPBOARD:
                            text = json.loads(payload.decode("utf-8")).get("text")
                            if clip is not None and isinstance(text, str):
                                await loop.run_in_executor(None, clip.received, text)
                        elif msg_type == MsgType.DENIED:
                            info = json.loads(payload.decode("utf-8"))
                            await websocket.send_json(
                                {"type": "error", "message": info.get("message", "Acesso negado."), "fatal": True}
                            )
                            stop.set()
                            break
                    except (ConnectionError, OSError, struct.error, RuntimeError, ValueError):
                        stop.set()
                        break

            async def heartbeat() -> None:
                # Keeps relay/NAT paths alive during long sessions with a still screen.
                while not stop.is_set():
                    await asyncio.sleep(20)
                    try:
                        chan.send(MsgType.PING)
                    except OSError:
                        stop.set()
                        break

            recv_task = asyncio.create_task(recv_inputs())
            pump_task = asyncio.create_task(pump_frames())
            beat_task = asyncio.create_task(heartbeat())
            await asyncio.wait([recv_task, pump_task, beat_task], return_when=asyncio.FIRST_COMPLETED)
            for t in (recv_task, pump_task, beat_task):
                t.cancel()
        except (ConnectionError, socket.timeout, OSError) as e:
            try:
                await websocket.send_json({"type": "error", "message": f"Não foi possível conectar: {e}"})
            except Exception:
                pass
        except (WebSocketDisconnect, json.JSONDecodeError, ValueError):
            pass
        finally:
            stop.set()
            if clip is not None:
                clip.stop()
            if agent_s is not None:
                agent_channel.registry.remove(agent_s.key)
            if sock:
                try:
                    sock.close()
                except OSError:
                    pass
            try:
                await websocket.close()
            except Exception:
                pass

    static = _static_dir()
    if static.is_dir():
        assets = static / "assets"
        if assets.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

        @app.get("/{full_path:path}")
        def spa(full_path: str) -> FileResponse:
            file_path = static / full_path
            if file_path.is_file():
                return FileResponse(file_path)
            return FileResponse(static / "index.html")

    return app
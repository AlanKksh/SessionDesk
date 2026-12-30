"""Talking to the SessionDesk server (servidor de passagem + contas), always over TLS.

The server's certificate is PINNED: the program remembers its fingerprint (or has
it built in, see server_config.py) and refuses any other server. So nobody can
pretend to be the server to steal logins.

RelayAgent   - keeps this Windows user reachable by ID (needs a logged-in account)
open_view    - connect to a remote ID through the server
query_online - online status of saved IDs
login / change_password / whoami / admin - account functions
"""
import hashlib
import json
import socket
import ssl
import threading
from typing import Callable, Optional

from sessiondesk.netutil import enable_keepalive

DEFAULT_RELAY_PORT = 21116

# Set by api_server: how to read/save the pinned fingerprint of the server.
get_pin: Callable[[], str] = lambda: ""
save_pin: Callable[[str], None] = lambda fp: None


class ServerError(ConnectionError):
    def __init__(self, message: str, code: str = ""):
        super().__init__(message)
        self.code = code


def parse_relay(address: str) -> Optional[tuple[str, int]]:
    address = (address or "").strip()
    if not address:
        return None
    if address.count(":") == 1:
        host, port = address.split(":")
        return host.strip(), int(port)
    return address, DEFAULT_RELAY_PORT


def _tls_context() -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    # Self-signed server: trust comes from the pinned fingerprint below, not from a CA.
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


_CTX = _tls_context()


def _connect(relay: tuple[str, int], timeout: float = 10.0) -> ssl.SSLSocket:
    raw = socket.create_connection(relay, timeout=timeout)
    raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    enable_keepalive(raw)
    try:
        s = _CTX.wrap_socket(raw, server_hostname=relay[0])
    except (ssl.SSLError, OSError):
        raw.close()
        raise ServerError("Não foi possível abrir conexão segura com o servidor.")
    fp = hashlib.sha256(s.getpeercert(binary_form=True) or b"").hexdigest()
    pinned = get_pin()
    if pinned and fp != pinned:
        s.close()
        raise ServerError(
            "ALERTA: o certificado do servidor não é o esperado. Conexão recusada por segurança "
            "(servidor trocado ou alguém tentando se passar por ele).",
            "pin",
        )
    if not pinned:
        save_pin(fp)  # first contact: remember this server
    return s


def send_line(sock: socket.socket, obj: dict) -> None:
    sock.sendall((json.dumps(obj) + "\n").encode("utf-8"))


def read_line(sock: socket.socket, limit: int = 65536) -> dict:
    """Reads one JSON line byte by byte so nothing of the binary stream after it is consumed."""
    buf = bytearray()
    while True:
        b = sock.recv(1)
        if not b:
            raise ConnectionError("relay closed")
        if b == b"\n":
            break
        buf += b
        if len(buf) > limit:
            raise ValueError("line too long")
    return json.loads(buf.decode("utf-8"))


def request(relay_address: str, payload: dict, timeout: float = 10.0) -> dict:
    relay = parse_relay(relay_address)
    if not relay:
        raise ServerError("Servidor não configurado.", "no_server")
    s = _connect(relay, timeout=timeout)
    try:
        send_line(s, payload)
        s.settimeout(timeout)
        return read_line(s)
    finally:
        s.close()


ERRORS = {
    "offline": "Esse ID não está online agora (programa fechado ou PC desligado).",
    "busy": "Servidor lotado, tente de novo.",
    "no_answer": "O PC remoto não respondeu.",
    "rate_limited": "Muitas tentativas seguidas. Aguarde um minuto.",
    "auth": "Sua sessão expirou. Entre na sua conta novamente.",
    "wrong": "Usuário ou senha incorretos.",
    "disabled": "Esta conta foi desativada pelo administrador.",
    "short": "A nova senha precisa ter pelo menos 8 caracteres.",
    "same": "A nova senha precisa ser diferente da atual.",
    "forbidden": "Somente a conta administradora pode fazer isso.",
    "must_change": "Crie sua senha nova antes de usar o SessionDesk.",
    "id_pw_unset": "O administrador ainda não definiu a senha de troca de ID.",
    "wrong_id_pw": "Senha de troca de ID incorreta.",
    "fixed": "Esta é uma conta fixa de usuário do notebook: a senha só muda pelo administrador.",
}


def _err(reply: dict) -> ServerError:
    code = str(reply.get("error", ""))
    if code == "locked":
        return ServerError(f"Muitas tentativas erradas. Aguarde {reply.get('retry', 60)} s.", code)
    return ServerError(ERRORS.get(code, code or "Erro no servidor."), code)


# ---------------------------------------------------------------- accounts
def login(relay_address: str, user: str, password: str) -> dict:
    r = request(relay_address, {"role": "login", "user": user, "password": password})
    if not r.get("ok"):
        raise _err(r)
    return r


def change_password(relay_address: str, token: str, old: str, new: str) -> dict:
    r = request(relay_address, {"role": "change_password", "token": token, "old": old, "new": new})
    if not r.get("ok"):
        raise _err(r)
    return r


def whoami(relay_address: str, token: str) -> dict:
    r = request(relay_address, {"role": "whoami", "token": token}, timeout=6.0)
    if not r.get("ok"):
        raise _err(r)
    return r


def admin(relay_address: str, token: str, action: str, **fields) -> dict:
    r = request(relay_address, {"role": "admin", "token": token, "action": action, **fields})
    if not r.get("ok"):
        raise _err(r)
    return r


def id_change(relay_address: str, token: str, password: str, old_id: str, old_key: str) -> dict:
    r = request(relay_address, {"role": "id_change", "token": token, "password": password, "old_id": old_id, "old_key": old_key})
    if not r.get("ok"):
        raise _err(r)
    return r


# ---------------------------------------------------------------- relay
def open_view(relay_address: str, peer_id: str, token: str) -> socket.socket:
    relay = parse_relay(relay_address)
    if not relay:
        raise ServerError("Servidor não configurado.", "no_server")
    s = _connect(relay, timeout=12.0)
    try:
        send_line(s, {"role": "view", "id": peer_id, "token": token})
        s.settimeout(20.0)
        reply = read_line(s)
        if not reply.get("ok"):
            raise _err(reply)
        s.settimeout(None)
        return s
    except Exception:
        s.close()
        raise


def query_online(relay_address: str, ids: list[str], token: str) -> set[str]:
    if not ids or not token:
        return set()
    try:
        return set(request(relay_address, {"role": "query", "ids": ids, "token": token}, timeout=3.0).get("online", []))
    except (OSError, ValueError):
        return set()


class RelayAgent:
    """Keeps this Windows user reachable by ID through the server; reconnects forever."""

    def __init__(
        self,
        relay_address: str,
        peer_id: str,
        key: str,
        token: str,
        on_incoming: Callable[[socket.socket, str, str, dict], None],
        on_auth_lost: Optional[Callable[[], None]] = None,
    ):
        self._relay = parse_relay(relay_address)
        self._id = peer_id
        self._key = key
        self._token = token
        self._on_incoming = on_incoming
        self._on_auth_lost = on_auth_lost
        self._stop = threading.Event()
        self._wake = threading.Event()  # "Tentar novamente": cuts the wait between attempts
        self._sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self.status = "desligado"
        self.online = False

    def start(self) -> None:
        if not self._relay:
            self.status = "não configurado"
            return
        if not self._token:
            self.status = "entre na sua conta"
            return
        self._thread = threading.Thread(target=self._run, name="RelayAgent", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass

    def retry_now(self) -> None:
        """Try the server again right away instead of waiting for the next attempt."""
        if not self.online:
            self._wake.set()

    def _pause(self, seconds: float) -> None:
        self._wake.wait(seconds)
        self._wake.clear()

    def _run(self) -> None:
        delay = 1.0
        while not self._stop.is_set():
            try:
                self.status = "conectando"
                s = _connect(self._relay, timeout=10.0)
                self._sock = s
                send_line(s, {"role": "host", "id": self._id, "key": self._key, "token": self._token})
                s.settimeout(30.0)
                reply = read_line(s)
                if not reply.get("ok"):
                    err = reply.get("error")
                    self.online = False
                    s.close()
                    if err == "auth":
                        self.status = "sessão da conta expirou — entre novamente"
                        if self._on_auth_lost:
                            self._on_auth_lost()
                        return
                    self.status = (
                        "Este ID está registrado em outro PC. Fale com o administrador."
                        if err == "id_taken"
                        else ERRORS["must_change"]
                        if err == "must_change"
                        else f"recusado: {err}"
                    )
                    self._pause(60)
                    continue
                self.online = True
                self.status = "online"
                delay = 1.0
                s.settimeout(90.0)  # server pings every 25 s
                while not self._stop.is_set():
                    msg = read_line(s)
                    if msg.get("cmd") == "open":
                        threading.Thread(target=self._open_data, args=(msg,), daemon=True).start()
            except ServerError as e:
                self.status = str(e)
                if e.code == "pin":
                    self.online = False
                    self._pause(300)
                    continue
            except (OSError, ValueError, ConnectionError):
                pass
            self.online = False
            if self._stop.is_set():
                break
            if not self.status.startswith("ALERTA"):
                self.status = "sem conexão com o servidor, tentando de novo"
            self._pause(delay)
            delay = min(delay * 2, 30.0)
        self.online = False
        self.status = "desligado"

    def _open_data(self, msg: dict) -> None:
        origin = str(msg.get("from", ""))
        account = {"user": str(msg.get("user", "")), "name": str(msg.get("user_name", ""))}
        try:
            s = _connect(self._relay, timeout=10.0)
            send_line(s, {"role": "data", "session": str(msg.get("session", ""))})
            s.settimeout(None)
            label = f"via servidor ({origin})" if origin else "via servidor"
            self._on_incoming(s, label, origin or "relay", account)
        except OSError:
            pass

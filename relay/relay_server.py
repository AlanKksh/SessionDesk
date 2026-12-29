#!/usr/bin/env python3
"""SessionDesk server (servidor de passagem + contas). Python 3.9+.

Run on any always-on machine with a public IP (e.g. Oracle Cloud Always Free):

    python3 relay_server.py --add-admin admin        # once: creates the MASTER account
    python3 relay_server.py --port 21116            # run (systemd does this)

Security model
  * Everything to/from this server goes over TLS (certificate created on first
    start; its fingerprint is printed and pinned by the SessionDesk programs).
  * Only accounts created by an admin can use the network: register an ID, see who
    is online, or connect to someone. Unknown people get nothing, even with an ID.
  * New/reset accounts get a DEFAULT password and must choose a new one at first
    login; the new password is stored only as a slow hash (scrypt), so not even the
    admin can read it. Wrong passwords lock the account/IP for a while.
  * The relay only pipes bytes between viewer and host; screen/keyboard/mouse are
    end-to-end encrypted with the host's access password, so the relay cannot see them.
"""
import argparse
import asyncio
import getpass
import hashlib
import hmac
import json
import logging
import os
import secrets
import ssl
import subprocess
import time
from typing import Optional

log = logging.getLogger("relay")

HELLO_MAX = 8192
OPEN_TIMEOUT = 15.0
PING_EVERY = 25.0
TOKEN_DAYS = 60  # login expires after this many days WITHOUT use (renewed on every use)
BASE = os.path.dirname(os.path.abspath(__file__))


# ============================================================ storage helpers
def _read(path: str):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _load(path: str) -> dict:
    data = _read(path)
    if data is None:
        data = _read(path + ".bak")  # damaged by a power cut: last good copy
    return data or {}


def _save(path: str, data: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    if _read(path) is not None:
        try:
            os.replace(path, path + ".bak")
        except OSError:
            pass
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def hash_password(password: str, salt: Optional[bytes] = None) -> str:
    salt = salt or os.urandom(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${dk.hex()}"


def check_password(password: str, stored: str) -> bool:
    try:
        _, salt, _dk = stored.split("$")
        return hmac.compare_digest(hash_password(password, bytes.fromhex(salt)), stored)
    except (ValueError, AttributeError):
        return False


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


# ============================================================ accounts
class Accounts:
    def __init__(self, folder: str):
        self.users_file = os.path.join(folder, "users.json")
        self.tokens_file = os.path.join(folder, "tokens.json")
        self.users: dict = _load(self.users_file)
        self.tokens: dict = _load(self.tokens_file)  # sha(token) -> {user, exp}
        self._fails: dict = {}  # key -> [count, locked_until, last_lock]

    def save(self) -> None:
        _save(self.users_file, self.users)
        _save(self.tokens_file, self.tokens)

    @staticmethod
    def norm(username: str) -> str:
        return "".join(ch for ch in str(username).strip().lower() if ch.isalnum() or ch in "._-")[:32]

    # ---- brute force protection ----
    def locked(self, *keys: str) -> int:
        now = time.time()
        waits = [int(st[1] - now) + 1 for k in keys for st in [self._fails.get(k)] if st and st[1] > now]
        return max(waits, default=0)

    def failed(self, *keys: str) -> None:
        now = time.time()
        for k in keys:
            st = self._fails.setdefault(k, [0, 0.0, 0.0])
            st[0] += 1
            if st[0] >= 5:
                st[2] = min(3600.0, st[2] * 2 if st[2] else 120.0)
                st[1] = now + st[2]
                st[0] = 0

    def succeeded(self, *keys: str) -> None:
        for k in keys:
            self._fails.pop(k, None)

    # ---- tokens ----
    def new_token(self, user: str) -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        self.tokens = {k: v for k, v in self.tokens.items() if v["exp"] > now}
        self.tokens[_sha(token)] = {"user": user, "exp": now + TOKEN_DAYS * 86400}
        self.save()
        return token

    def user_of(self, token: str) -> Optional[str]:
        info = self.tokens.get(_sha(str(token))) if token else None
        now = time.time()
        if not info or info["exp"] < now:
            return None
        u = self.users.get(info["user"])
        if not u or u.get("disabled"):
            return None
        if info["exp"] - now < (TOKEN_DAYS - 1) * 86400:
            info["exp"] = now + TOKEN_DAYS * 86400  # sliding expiry, saved at most ~once a day
            self.save()
        return info["user"]

    def revoke_user(self, user: str) -> None:
        self.tokens = {k: v for k, v in self.tokens.items() if v["user"] != user}
        self.save()

    # ---- users ----
    def create(self, username: str, name: str, default_password: str, admin: bool = False, fixed: bool = False) -> str:
        """fixed=True: account of a notebook Windows user. The admin picks its password
        (may be short or empty), it is never forced to change and cannot be changed by
        the account itself; it never has admin powers."""
        u = self.norm(username)
        if len(u) < 3:
            raise ValueError("Usuário precisa ter pelo menos 3 letras/números.")
        if u in self.users:
            raise ValueError("Esse usuário já existe.")
        if not fixed and len(default_password) < 6:
            raise ValueError("A senha padrão precisa ter pelo menos 6 caracteres.")
        self.users[u] = {
            "name": name.strip()[:60] or u,
            "pw": hash_password(default_password),
            "must_change": not fixed,
            "fixed": bool(fixed),
            "admin": bool(admin) and not fixed,
            "disabled": False,
            "created": time.strftime("%Y-%m-%d %H:%M"),
            "last_login": "",
        }
        self.save()
        return u


# ============================================================ relay
class Relay:
    def __init__(self, folder: str, max_sessions: int, updates_dir: str):
        self.folder = folder
        self.max_sessions = max_sessions
        self.updates_dir = updates_dir
        self.acc = Accounts(folder)
        self.ids_file = os.path.join(folder, "ids.json")
        self.owners: dict = _load(self.ids_file)  # id -> {"key": sha, "user": username}
        self.settings_file = os.path.join(folder, "settings.json")
        self.settings: dict = _load(self.settings_file)  # id_change_pw: hash chosen by the master
        self.hosts: dict = {}  # id -> control writer
        self.host_user: dict = {}  # id -> username
        self.pending: dict = {}
        self.sessions = 0
        self.view_hits: dict = {}

    @staticmethod
    async def read_hello(reader: asyncio.StreamReader) -> dict:
        line = await asyncio.wait_for(reader.readline(), timeout=15)
        if not line or len(line) > HELLO_MAX:
            raise ValueError("bad hello")
        data = json.loads(line.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("bad hello")
        return data

    @staticmethod
    async def send_line(writer, obj: dict) -> None:
        writer.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
        await writer.drain()

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername")
        ip = str(peer[0]) if peer else "?"
        try:
            hello = await self.read_hello(reader)
            role = hello.get("role")
            if role == "login":
                await self.send_line(writer, self.login(hello, ip))
            elif role == "change_password":
                await self.send_line(writer, self.change_password(hello, ip))
            elif role == "whoami":
                user = self.acc.user_of(hello.get("token", ""))
                await self.send_line(writer, self.user_info(user) if user else {"ok": False, "error": "auth"})
            elif role == "admin":
                await self.send_line(writer, self.admin(hello))
            elif role == "update_info":
                await self.send_line(writer, self.update_info())
            elif role == "update_get":
                await self.send_update(writer)
            elif role == "data":
                await self.handle_data(hello, reader, writer)
            else:
                # everything below requires a valid account
                user = self.acc.user_of(hello.get("token", ""))
                if not user:
                    await self.send_line(writer, {"ok": False, "error": "auth"})
                    return
                if self.acc.users.get(user, {}).get("must_change"):
                    # still on the default password the admin knows: no access until it is changed
                    await self.send_line(writer, {"ok": False, "error": "must_change"})
                    return
                if role == "id_change":
                    await self.send_line(writer, self.id_change(hello, user, ip))
                elif role == "host":
                    await self.handle_host(hello, user, reader, writer)
                elif role == "view":
                    await self.handle_view(hello, user, reader, writer, ip)
                elif role == "query":
                    ids = [str(i) for i in hello.get("ids", [])][:500]
                    await self.send_line(writer, {"online": [i for i in ids if i in self.hosts]})
        except (asyncio.TimeoutError, ValueError, ConnectionError, OSError, ssl.SSLError):
            pass
        finally:
            if not writer.is_closing():
                writer.close()

    # ------------------------------------------------------------ accounts
    def user_info(self, user: str) -> dict:
        u = self.acc.users[user]
        return {
            "ok": True,
            "user": user,
            "name": u["name"],
            "admin": u.get("admin", False),
            "must_change": u.get("must_change", False),
            "fixed": u.get("fixed", False),
        }

    def login(self, hello: dict, ip: str) -> dict:
        user = self.acc.norm(hello.get("user", ""))
        retry = self.acc.locked(f"u:{user}", f"ip:{ip}")
        if retry:
            return {"ok": False, "error": "locked", "retry": retry}
        u = self.acc.users.get(user)
        if not u or not check_password(str(hello.get("password", "")), u["pw"]):
            self.acc.failed(f"u:{user}", f"ip:{ip}")
            return {"ok": False, "error": "wrong"}
        if u.get("disabled"):
            return {"ok": False, "error": "disabled"}
        self.acc.succeeded(f"u:{user}", f"ip:{ip}")
        u["last_login"] = time.strftime("%Y-%m-%d %H:%M")
        token = self.acc.new_token(user)
        log.info("login %s from %s", user, ip)
        return {**self.user_info(user), "token": token}

    def change_password(self, hello: dict, ip: str) -> dict:
        user = self.acc.user_of(hello.get("token", ""))
        if not user:
            return {"ok": False, "error": "auth"}
        u = self.acc.users[user]
        if u.get("fixed"):
            return {"ok": False, "error": "fixed"}
        if self.acc.locked(f"u:{user}"):
            return {"ok": False, "error": "locked"}
        if not check_password(str(hello.get("old", "")), u["pw"]):
            self.acc.failed(f"u:{user}", f"ip:{ip}")
            return {"ok": False, "error": "wrong"}
        new = str(hello.get("new", ""))
        if len(new) < 8:
            return {"ok": False, "error": "short"}
        if check_password(new, u["pw"]):
            return {"ok": False, "error": "same"}
        u["pw"] = hash_password(new)
        u["must_change"] = False
        self.acc.revoke_user(user)  # logs out every other device of this account
        token = self.acc.new_token(user)
        log.info("password changed %s", user)
        return {**self.user_info(user), "token": token}

    def id_change(self, hello: dict, user: str, ip: str) -> dict:
        """Changing a PC's ID needs the password only the master knows."""
        stored = self.settings.get("id_change_pw")
        if not stored:
            return {"ok": False, "error": "id_pw_unset"}
        retry = self.acc.locked(f"idpw:{user}", f"ip:{ip}")
        if retry:
            return {"ok": False, "error": "locked", "retry": retry}
        if not check_password(str(hello.get("password", "")), stored):
            self.acc.failed(f"idpw:{user}", f"ip:{ip}")
            log.warning("wrong ID-change password from %s (%s)", user, ip)
            return {"ok": False, "error": "wrong_id_pw"}
        self.acc.succeeded(f"idpw:{user}", f"ip:{ip}")
        # Free the old ID (only if it really belongs to the PC asking).
        old_id, old_key = str(hello.get("old_id", "")), str(hello.get("old_key", ""))
        owner = self.owners.get(old_id)
        if owner and old_key and secrets.compare_digest(owner["key"], _sha(old_key)):
            del self.owners[old_id]
            _save(self.ids_file, self.owners)
            w = self.hosts.pop(old_id, None)
            self.host_user.pop(old_id, None)
            if w:
                w.close()
        log.info("ID change authorized for %s: %s", user, old_id)
        return {"ok": True}

    def admin(self, hello: dict) -> dict:
        user = self.acc.user_of(hello.get("token", ""))
        me = self.acc.users.get(user or "", {})
        if not user or not me.get("admin") or me.get("must_change"):
            return {"ok": False, "error": "forbidden"}
        action = hello.get("action")
        target = self.acc.norm(hello.get("user", ""))
        try:
            if action == "list":
                online_by_user: dict = {}
                for hid, owner in self.host_user.items():
                    online_by_user.setdefault(owner, []).append(hid)
                users = []
                for k, v in sorted(self.acc.users.items()):
                    users.append(
                        {
                            "user": k,
                            "name": v["name"],
                            "admin": v.get("admin", False),
                            "master": v.get("master", False),
                            "fixed": v.get("fixed", False),
                            "disabled": v.get("disabled", False),
                            "mustChange": v.get("must_change", False),
                            "created": v.get("created", ""),
                            "lastLogin": v.get("last_login", ""),
                            "onlineIds": online_by_user.get(k, []),
                        }
                    )
                return {"ok": True, "users": users, "idPasswordSet": bool(self.settings.get("id_change_pw"))}
            if action == "set_id_password":
                pw = str(hello.get("password", ""))
                if len(pw) < 6:
                    return {"ok": False, "error": "A senha de troca de ID precisa ter pelo menos 6 caracteres."}
                self.settings["id_change_pw"] = hash_password(pw)
                _save(self.settings_file, self.settings)
                log.info("admin %s set the ID-change password", user)
                return {"ok": True}
            if action == "create":
                u = self.acc.create(
                    target, str(hello.get("name", "")), str(hello.get("password", "")), bool(hello.get("admin")),
                    bool(hello.get("fixed")),
                )
                log.info("admin %s created %s", user, u)
                return {"ok": True, "user": u}
            if target not in self.acc.users:
                return {"ok": False, "error": "Usuário não encontrado."}
            t = self.acc.users[target]
            if t.get("master") and (
                action in ("reset", "disable", "delete", "set_admin") or (action == "rename" and target != user)
            ):
                return {"ok": False, "error": "A conta mestre é protegida e não pode ser alterada."}
            if action == "reset":
                pw = str(hello.get("password", ""))
                if not t.get("fixed") and len(pw) < 6:
                    return {"ok": False, "error": "A senha padrão precisa ter pelo menos 6 caracteres."}
                t["pw"] = hash_password(pw)
                t["must_change"] = not t.get("fixed")
                self.acc.revoke_user(target)
                log.info("admin %s reset password of %s", user, target)
            elif action in ("disable", "enable"):
                if target == user:
                    return {"ok": False, "error": "Você não pode desativar a própria conta."}
                t["disabled"] = action == "disable"
                if t["disabled"]:
                    self.acc.revoke_user(target)
                    self.kick_user(target)
            elif action == "rename":
                t["name"] = str(hello.get("name", "")).strip()[:60] or t["name"]
            elif action == "set_admin":
                if target == user:
                    return {"ok": False, "error": "Você não pode mudar a própria permissão."}
                if t.get("fixed") and hello.get("admin"):
                    return {"ok": False, "error": "Conta fixa de usuário do notebook não pode ser administradora."}
                t["admin"] = bool(hello.get("admin"))
            elif action == "delete":
                if target == user:
                    return {"ok": False, "error": "Você não pode apagar a própria conta."}
                del self.acc.users[target]
                self.acc.revoke_user(target)
                self.kick_user(target)
                self.owners = {k: v for k, v in self.owners.items() if v.get("user") != target}
                _save(self.ids_file, self.owners)
            else:
                return {"ok": False, "error": "ação desconhecida"}
            self.acc.save()
            return {"ok": True}
        except ValueError as e:
            return {"ok": False, "error": str(e)}

    def kick_user(self, user: str) -> None:
        for hid, owner in list(self.host_user.items()):
            if owner == user and hid in self.hosts:
                self.hosts[hid].close()

    # ------------------------------------------------------------ updates
    def update_info(self) -> dict:
        try:
            info = _load(os.path.join(self.updates_dir, "version.json"))
            exe = os.path.join(self.updates_dir, "SessionDesk.exe")
            if os.path.getsize(exe) != int(info["size"]):
                return {"ok": False, "error": "incomplete"}
            return {"ok": True, **{k: info[k] for k in ("version", "sha256", "size", "signature")}}
        except (OSError, ValueError, KeyError):
            return {"ok": False, "error": "none"}

    async def send_update(self, writer) -> None:
        info = self.update_info()
        if not info.get("ok"):
            await self.send_line(writer, info)
            return
        await self.send_line(writer, {"ok": True, "size": info["size"]})
        with open(os.path.join(self.updates_dir, "SessionDesk.exe"), "rb") as f:
            while True:
                chunk = f.read(256 * 1024)
                if not chunk:
                    break
                writer.write(chunk)
                await writer.drain()

    # ------------------------------------------------------------ relay
    async def handle_host(self, hello, user, reader, writer) -> None:
        hid = str(hello.get("id", ""))
        key = str(hello.get("key", ""))
        if not (hid.isdigit() and 9 <= len(hid) <= 12 and len(key) >= 16):
            await self.send_line(writer, {"ok": False, "error": "invalid"})
            return
        owner = self.owners.get(hid)
        if owner is None:
            self.owners[hid] = {"key": _sha(key), "user": user}
            _save(self.ids_file, self.owners)
        elif not secrets.compare_digest(owner["key"], _sha(key)):
            await self.send_line(writer, {"ok": False, "error": "id_taken"})
            return
        elif owner.get("user") != user:
            owner["user"] = user
            _save(self.ids_file, self.owners)
        old = self.hosts.get(hid)
        if old and old is not writer:
            old.close()
        self.hosts[hid] = writer
        self.host_user[hid] = user
        log.info("host online %s (%s)", hid, user)
        await self.send_line(writer, {"ok": True})
        try:
            while True:
                try:
                    line = await asyncio.wait_for(reader.readline(), timeout=PING_EVERY)
                    if not line:
                        break
                except asyncio.TimeoutError:
                    await self.send_line(writer, {"cmd": "ping"})
        finally:
            if self.hosts.get(hid) is writer:
                del self.hosts[hid]
                self.host_user.pop(hid, None)
            log.info("host offline %s", hid)

    def _too_many_views(self, ip: str, per_minute: int = 20) -> bool:
        now = time.time()
        hits = [t for t in self.view_hits.get(ip, []) if now - t < 60]
        hits.append(now)
        self.view_hits[ip] = hits
        if len(self.view_hits) > 10000:
            self.view_hits = {k: v for k, v in self.view_hits.items() if v and now - v[-1] < 60}
        return len(hits) > per_minute

    async def handle_view(self, hello, user, reader, writer, ip) -> None:
        hid = str(hello.get("id", ""))
        if self._too_many_views(ip):
            await self.send_line(writer, {"ok": False, "error": "rate_limited"})
            return
        host = self.hosts.get(hid)
        if host is None:
            await self.send_line(writer, {"ok": False, "error": "offline"})
            return
        if self.sessions >= self.max_sessions:
            await self.send_line(writer, {"ok": False, "error": "busy"})
            return
        token = secrets.token_urlsafe(18)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self.pending[token] = fut
        try:
            # The host learns WHICH ACCOUNT is visiting (vouched for by this server).
            u = self.acc.users.get(user, {})
            await self.send_line(
                host,
                {"cmd": "open", "session": token, "from": ip, "user": user, "user_name": u.get("name", user)},
            )
            h_reader, h_writer = await asyncio.wait_for(fut, timeout=OPEN_TIMEOUT)
        except (asyncio.TimeoutError, ConnectionError, OSError):
            await self.send_line(writer, {"ok": False, "error": "no_answer"})
            return
        finally:
            self.pending.pop(token, None)
        await self.send_line(writer, {"ok": True})
        self.sessions += 1
        started = time.time()
        log.info("session %s -> %s start (%d active)", user, hid, self.sessions)
        try:
            await pipe_both(reader, writer, h_reader, h_writer)
        finally:
            self.sessions -= 1
            log.info("session %s -> %s end after %ds", user, hid, int(time.time() - started))

    async def handle_data(self, hello, reader, writer) -> None:
        fut: Optional[asyncio.Future] = self.pending.get(str(hello.get("session", "")))
        if fut is None or fut.done():
            return
        done = asyncio.get_running_loop().create_future()
        fut.set_result((reader, _Closer(writer, done)))
        await done


class _Closer:
    def __init__(self, writer, done: asyncio.Future):
        self._w = writer
        self._done = done

    def __getattr__(self, name):
        return getattr(self._w, name)

    def close(self):
        self._w.close()
        if not self._done.done():
            self._done.set_result(None)


async def _pump(src: asyncio.StreamReader, dst) -> None:
    try:
        while True:
            data = await src.read(256 * 1024)
            if not data:
                break
            dst.write(data)
            await dst.drain()
    except (ConnectionError, OSError, ssl.SSLError):
        pass


async def pipe_both(r1, w1, r2, w2) -> None:
    t1 = asyncio.create_task(_pump(r1, w2))
    t2 = asyncio.create_task(_pump(r2, w1))
    await asyncio.wait([t1, t2], return_when=asyncio.FIRST_COMPLETED)
    for t in (t1, t2):
        t.cancel()
    for w in (w1, w2):
        try:
            w.close()
        except Exception:
            pass


def _keepalive(writer) -> None:
    import socket

    sock = writer.get_extra_info("socket")
    if sock is None:
        return
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        if hasattr(socket, "TCP_KEEPIDLE"):
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 20)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 5)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 4)
    except OSError:
        pass


# ============================================================ TLS
def ensure_certificate(folder: str) -> tuple:
    """Self-signed certificate (created once). Returns (cert, key, sha256 fingerprint)."""
    cert, key = os.path.join(folder, "server.crt"), os.path.join(folder, "server.key")
    if not (os.path.exists(cert) and os.path.exists(key)):
        try:
            _make_cert_cryptography(cert, key)
        except ImportError:
            subprocess.run(
                ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3650",
                 "-subj", "/CN=SessionDesk", "-keyout", key, "-out", cert],
                check=True,
                capture_output=True,
            )
        try:
            os.chmod(key, 0o600)
        except OSError:
            pass
    with open(cert, encoding="ascii") as f:
        der = ssl.PEM_cert_to_DER_cert(f.read())
    return cert, key, hashlib.sha256(der).hexdigest()


def _make_cert_cryptography(cert_path: str, key_path: str) -> None:
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "SessionDesk")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=3650))
        .sign(key, hashes.SHA256())
    )
    with open(key_path, "wb") as f:
        f.write(
            key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )
        )
    with open(cert_path, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))


# ============================================================ main
async def main_async(args) -> None:
    relay = Relay(args.data_dir, args.max_sessions, args.updates_dir)
    cert, key, fp = ensure_certificate(args.data_dir)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert, key)

    async def on_conn(reader, writer):
        _keepalive(writer)
        await relay.handle(reader, writer)

    server = await asyncio.start_server(on_conn, args.bind, args.port, ssl=ctx, limit=HELLO_MAX * 2)
    log.info("SessionDesk server on %s:%d (TLS)", args.bind, args.port)
    log.info("Impressao digital (coloque no SessionDesk): %s", fp)
    # WebSocket front door for phones (same protocol; TLS is added by a front like
    # `tailscale serve`). Optional: only if the websockets library is installed.
    if args.ws_port:
        try:
            from ws_bridge import start_ws_bridge

            await start_ws_bridge(relay, args.ws_bind, args.ws_port)
        except ImportError:
            log.warning("Ponte WebSocket desativada: instale 'websockets' para o app de celular.")
    if not relay.acc.users:
        log.warning("Nenhuma conta ainda! Crie a conta mestre: python3 relay_server.py --add-admin SEU_USUARIO")
    async with server:
        await server.serve_forever()


def add_admin(args) -> None:
    acc = Accounts(args.data_dir)
    user = Accounts.norm(args.add_admin)
    exists = user in acc.users
    if exists:
        print(f"A conta '{user}' já existe: vamos definir uma senha nova para ela (e garantir que é administradora).")
        name = acc.users[user]["name"]
    else:
        name = os.environ.get("SESSIONDESK_ADMIN_NAME") or input("Seu nome: ").strip() or user
    while True:
        env_pw = os.environ.get("SESSIONDESK_ADMIN_PASSWORD")
        pw = env_pw or getpass.getpass("Senha da conta mestre (mín. 8, não aparece ao digitar): ")
        if len(pw) < 8:
            print("Muito curta.")
            continue
        if not env_pw and getpass.getpass("Repita a senha: ") != pw:
            print("As duas senhas não são iguais. Tente de novo.")
            continue
        break
    if exists:
        u = acc.users[user]
        u["pw"] = hash_password(pw)
        u["admin"] = True
        u["disabled"] = False
        acc.revoke_user(user)
    else:
        acc.create(user, name, pw, admin=True)
    acc.users[user]["must_change"] = False  # the master chose it right now
    acc.users[user]["master"] = True  # protected: no other admin can reset/disable/delete it
    acc.save()
    print(f"Conta mestre '{user}' {'atualizada' if exists else 'criada'}.")
    if os.name != "nt":
        print("Se o servidor já estiver rodando, reinicie: sudo systemctl restart sessiondesk-relay")


def main() -> None:
    ap = argparse.ArgumentParser(description="SessionDesk server")
    ap.add_argument("--bind", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=21116)
    ap.add_argument("--data-dir", default=BASE, help="users, IDs, certificate (keep private)")
    ap.add_argument("--max-sessions", type=int, default=50)
    ap.add_argument("--ws-port", type=int, default=21117, help="WebSocket bridge for phones (0 disables)")
    ap.add_argument("--ws-bind", default="127.0.0.1", help="bind for the WebSocket bridge (keep local; TLS front before it)")
    ap.add_argument("--updates-dir", default=os.path.join(BASE, "updates"))
    ap.add_argument("--add-admin", metavar="USUARIO", help="create the master account and exit")
    ap.add_argument("--fingerprint", action="store_true", help="print the TLS fingerprint and exit")
    args = ap.parse_args()
    os.makedirs(args.data_dir, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if args.add_admin:
        add_admin(args)
        return
    if args.fingerprint:
        print(ensure_certificate(args.data_dir)[2])
        return
    try:
        asyncio.run(main_async(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

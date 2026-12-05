"""Encrypted, password-authenticated channel between viewer and host.

The access password (set by whoever installed SessionDesk on that Windows user)
is NEVER sent over the network. Both sides derive keys from it:

  viewer -> host   HELLO     {n: name, id: viewer id, nv: random 32 bytes}
  host   -> viewer CHALLENGE {salt, nh: random 32 bytes}        (or AUTH_FAIL {locked, retry})
  both:  pk  = scrypt(password, salt)          (slow on purpose: hard to brute force)
         keys = HKDF(pk, nv || nh)  -> auth key + one AES-256-GCM key per direction
  viewer -> host   PROOF     HMAC(auth, "viewer" | nv | nh)
  host   -> viewer AUTH_OK   HMAC(auth, "host" | nv | nh)       (viewer checks the host too:
                                                                  a fake PC cannot pretend)
  then every message is sealed with AES-256-GCM (fresh keys per session, counter
  nonces, tamper-proof). Not even the relay server can read screen/keyboard/mouse.
"""
import base64
import hashlib
import hmac
import json
import os
import socket
import struct
import threading
from typing import Optional

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from sessiondesk.protocol import MsgType, pack_message, read_message

PROTOCOL_VERSION = 2
MIN_PROTOCOL = 2  # oldest peer protocol this version still talks to


def _app_version() -> str:
    from sessiondesk import __version__

    return __version__
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**15, 8, 1


class AuthError(Exception):
    """code: "" | "locked" | "update_self" (this PC is too old) | "update_remote" (the other PC is)."""

    def __init__(self, message: str, retry_after: int = 0, code: str = ""):
        super().__init__(message)
        self.retry_after = retry_after
        self.code = code


class VersionTooOld(Exception):
    pass


_REMOTE_OLD = (
    "O PC remoto usa uma versão antiga do SessionDesk. Ele se atualiza sozinho quando ninguém "
    "estiver conectado nele — tente de novo em alguns minutos."
)


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def _unb64(s: str) -> bytes:
    return base64.b64decode(s.encode("ascii"))


def password_key(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, maxmem=64 * 1024 * 1024, dklen=32
    )


def _derive(pk: bytes, nv: bytes, nh: bytes) -> tuple[bytes, bytes, bytes]:
    okm = HKDF(algorithm=hashes.SHA256(), length=96, salt=nv + nh, info=b"sessiondesk v2").derive(pk)
    return okm[:32], okm[32:64], okm[64:96]


def _proof(auth_key: bytes, who: bytes, nv: bytes, nh: bytes) -> bytes:
    return hmac.new(auth_key, who + nv + nh, hashlib.sha256).digest()


class SecureChannel:
    """AES-256-GCM sealed messages over a socket. send() is thread-safe."""

    def __init__(self, sock: socket.socket, send_key: bytes, recv_key: bytes):
        self.sock = sock
        self._tx = AESGCM(send_key)
        self._rx = AESGCM(recv_key)
        self._tx_ctr = 0
        self._rx_ctr = 0
        self._send_lock = threading.Lock()

    @staticmethod
    def _nonce(ctr: int) -> bytes:
        return b"\x00\x00\x00\x00" + struct.pack(">Q", ctr)

    def send(self, msg_type: int, payload: bytes = b"") -> None:
        with self._send_lock:
            sealed = self._tx.encrypt(self._nonce(self._tx_ctr), bytes([msg_type]) + payload, None)
            self._tx_ctr += 1
            self.sock.sendall(pack_message(MsgType.SEALED, sealed))

    def recv(self) -> tuple[int, bytes]:
        outer, data = read_message(self.sock)
        if outer != MsgType.SEALED:
            raise ConnectionError("unencrypted message rejected")
        try:
            plain = self._rx.decrypt(self._nonce(self._rx_ctr), data, None)
        except Exception as e:  # InvalidTag: tampered or wrong key
            raise ConnectionError("integrity check failed") from e
        self._rx_ctr += 1
        return plain[0], plain[1:]


# ---------------------------------------------------------------- viewer side
def client_handshake(
    sock: socket.socket,
    password: str,
    client_name: str,
    client_id: str,
    visitor_token: str = "",
    profile: Optional[dict] = None,
) -> SecureChannel:
    nv = os.urandom(32)
    hello = {"v": PROTOCOL_VERSION, "app": _app_version(), "n": client_name, "id": client_id, "nv": _b64(nv)}
    sock.sendall(pack_message(MsgType.HELLO, json.dumps(hello).encode("utf-8")))
    t, payload = read_message(sock)
    if t == MsgType.AUTH_FAIL:
        _raise_fail(payload)
    if t != MsgType.CHALLENGE:
        raise AuthError(_REMOTE_OLD, code="update_remote")
    ch = json.loads(payload.decode("utf-8"))
    if int(ch.get("v", 0)) < MIN_PROTOCOL:
        raise AuthError(_REMOTE_OLD, code="update_remote")
    salt, nh = _unb64(ch["salt"]), _unb64(ch["nh"])
    if len(nh) != 32 or not 16 <= len(salt) <= 64:
        raise AuthError("Resposta inválida do PC remoto.")
    auth, k_v2h, k_h2v = _derive(password_key(password, salt), nv, nh)
    sock.sendall(pack_message(MsgType.PROOF, _proof(auth, b"viewer", nv, nh)))
    t, payload = read_message(sock)
    if t == MsgType.AUTH_FAIL:
        _raise_fail(payload)
    if t != MsgType.AUTH_OK or not hmac.compare_digest(payload, _proof(auth, b"host", nv, nh)):
        raise AuthError("O PC remoto não comprovou a senha (possível impostor).")
    chan = SecureChannel(sock, k_v2h, k_h2v)
    ident = {"id": client_id, "name": client_name, "token": visitor_token, **(profile or {})}
    chan.send(MsgType.IDENTIFY, json.dumps(ident).encode("utf-8"))
    return chan


def _raise_fail(payload: bytes) -> None:
    if not payload:
        # Versions before 0.2 answered our handshake with an empty AUTH_FAIL.
        raise AuthError(_REMOTE_OLD, code="update_remote")
    try:
        info = json.loads(payload.decode("utf-8"))
    except ValueError:
        info = {}
    if info.get("reason") == "locked":
        retry = int(info.get("retry", 60))
        raise AuthError(f"Muitas senhas erradas. Bloqueado por {retry} s.", retry, code="locked")
    if info.get("reason") == "version":
        raise AuthError(
            f"Seu SessionDesk está desatualizado (o outro PC usa a versão {info.get('app', 'nova')}).",
            code="update_self",
        )
    raise AuthError("Senha incorreta.")


# ------------------------------------------------------------------ host side
class HostAuth:
    """Host-side key material: scrypt runs once (cached), not once per attempt."""

    def __init__(self, password: str, salt: bytes):
        self.salt = salt
        self._pk = password_key(password, salt) if password else b""

    def handshake(self, sock: socket.socket) -> tuple[Optional[SecureChannel], dict]:
        """Returns (channel or None if wrong password, hello info). Raises on protocol errors."""
        t, payload = read_message(sock)
        if t != MsgType.HELLO:
            raise ConnectionError("old or unknown client")
        hello = json.loads(payload.decode("utf-8"))
        if int(hello.get("v", 0)) < MIN_PROTOCOL:
            raise VersionTooOld()
        nv = _unb64(hello["nv"])
        if len(nv) != 32:
            raise ConnectionError("bad nonce")
        info = {
            "name": str(hello.get("n") or "Visitante")[:64],
            "id": str(hello.get("id") or "")[:32],
            "app": str(hello.get("app") or "")[:16],
        }
        nh = os.urandom(32)
        challenge = {"v": PROTOCOL_VERSION, "app": _app_version(), "salt": _b64(self.salt), "nh": _b64(nh)}
        sock.sendall(pack_message(MsgType.CHALLENGE, json.dumps(challenge).encode("utf-8")))
        t, proof = read_message(sock)
        if t != MsgType.PROOF or not self._pk:
            return None, info
        auth, k_v2h, k_h2v = _derive(self._pk, nv, nh)
        if not hmac.compare_digest(proof, _proof(auth, b"viewer", nv, nh)):
            return None, info
        sock.sendall(pack_message(MsgType.AUTH_OK, _proof(auth, b"host", nv, nh)))
        return SecureChannel(sock, k_h2v, k_v2h), info

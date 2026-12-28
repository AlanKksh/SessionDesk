import json
import struct
from enum import IntEnum


class MsgType(IntEnum):
    AUTH = 1
    AUTH_OK = 2
    AUTH_FAIL = 3
    PING = 4
    PONG = 5
    FRAME = 6
    INPUT = 7
    SCREEN_INFO = 8
    HELLO = 9  # v2 secure handshake
    CHALLENGE = 10
    PROOF = 11
    SEALED = 12  # AES-GCM sealed inner message
    TILES = 13  # changed screen squares only
    IDENTIFY = 14  # viewer -> host: who I am (sealed)
    PERMS = 15  # host -> viewer: what I may do
    DENIED = 16  # host -> viewer: access blocked by the owner
    AUDIO = 18  # host -> viewer: [u32 rate][u8 channels] + 16-bit PCM (sealed)
    AUDIO_CTRL = 19  # viewer -> host: {"on": bool} send me the sound or stop
    CLIPBOARD = 17  # both ways: text copied on one PC, for Ctrl+V on the other (sealed)
    MONITORS = 20  # host -> viewer: {"count", "current", "sizes"} monitors of that PC
    SELECT_MONITOR = 21  # viewer -> host: {"index"} show this monitor (0 = all)


MAX_MESSAGE = 32 * 1024 * 1024  # stops a malicious peer from exhausting memory


def pack_message(msg_type: int, payload: bytes = b"") -> bytes:
    return struct.pack(">BI", msg_type, len(payload)) + payload


def read_exact(sock, size: int) -> bytes:
    buf = bytearray()
    while len(buf) < size:
        chunk = sock.recv(size - len(buf))
        if not chunk:
            raise ConnectionError("closed")
        buf.extend(chunk)
    return bytes(buf)


def read_message(sock) -> tuple[int, bytes]:
    header = read_exact(sock, 5)
    msg_type, length = struct.unpack(">BI", header)
    if length > MAX_MESSAGE:
        raise ConnectionError("message too large")
    payload = read_exact(sock, length) if length else b""
    return msg_type, payload


def parse_auth_payload(payload: bytes) -> tuple[str, str, str]:
    text = payload.decode("utf-8", errors="replace").strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
            pwd = str(data.get("password") or data.get("p") or "")
            name = str(data.get("clientName") or data.get("n") or "Visitante").strip() or "Visitante"
            cid = str(data.get("clientId") or data.get("id") or "").strip()
            return pwd, name, cid
        except json.JSONDecodeError:
            return text, "Visitante", ""
    return text, "Visitante", ""


def pack_auth(password: str, client_name: str = "", client_id: str = "") -> bytes:
    if client_name or client_id:
        payload = json.dumps(
            {"p": password, "n": client_name, "id": client_id},
            ensure_ascii=False,
        ).encode("utf-8")
    else:
        payload = password.encode("utf-8")
    return pack_message(MsgType.AUTH, payload)


def pack_frame(jpeg: bytes) -> bytes:
    return pack_message(MsgType.FRAME, jpeg)


def pack_screen_info(width: int, height: int) -> bytes:
    return pack_message(MsgType.SCREEN_INFO, struct.pack(">II", width, height))


def unpack_screen_info(payload: bytes) -> tuple[int, int]:
    return struct.unpack(">II", payload)
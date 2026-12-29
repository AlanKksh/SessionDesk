"""Emits JSON test vectors from the REAL host crypto (src/sessiondesk/secure_channel.py),
so the browser port can prove it derives identical keys and seals wire-compatible messages.
Run from the repo root:  python web/test/securechannel_vectors.py
"""
import base64
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: E402

from sessiondesk.secure_channel import _derive, _proof, password_key  # noqa: E402


def b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def nonce(ctr: int) -> bytes:
    return b"\x00\x00\x00\x00" + struct.pack(">Q", ctr)


password = "SenhaDeTeste#123çãõ"
salt = bytes(range(16))
nv = bytes(range(32))
nh = bytes(range(100, 132))

pk = password_key(password, salt)
auth, k_v2h, k_h2v = _derive(pk, nv, nh)

tx = AESGCM(k_v2h)  # viewer -> host
rx = AESGCM(k_h2v)  # host -> viewer
sealed0 = tx.encrypt(nonce(0), bytes([14]) + b'{"hello":"world"}', None)
sealed1 = tx.encrypt(nonce(1), bytes([7]) + b"second message", None)
host0 = rx.encrypt(nonce(0), bytes([8]) + b"screen-info-from-host", None)

print(
    json.dumps(
        {
            "password": password,
            "salt": b64(salt),
            "nv": b64(nv),
            "nh": b64(nh),
            "pk": b64(pk),
            "auth": b64(auth),
            "kV2H": b64(k_v2h),
            "kH2V": b64(k_h2v),
            "proofViewer": b64(_proof(auth, b"viewer", nv, nh)),
            "proofHost": b64(_proof(auth, b"host", nv, nh)),
            "sealed0": b64(sealed0),
            "sealed1": b64(sealed1),
            "host0": b64(host0),
        }
    )
)

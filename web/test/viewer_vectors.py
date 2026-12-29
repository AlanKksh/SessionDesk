"""Expected INPUT payloads and host messages (same struct formats as input_inject /
host_server), so the browser viewer builders/parsers are proven wire-compatible.
Run:  python web/test/viewer_vectors.py
"""
import base64
import json
import struct


def b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


tiles = struct.pack(">H", 2)
tiles += struct.pack(">HHHHI", 0, 0, 128, 128, 3) + b"\xff\xd8\xff"
tiles += struct.pack(">HHHHI", 128, 0, 64, 128, 2) + b"\xaa\xbb"

print(
    json.dumps(
        {
            "move": b64(struct.pack(">Bii", 1, 100, -200)),
            "click": b64(struct.pack(">BBBii", 2, 1, 1, 5, 6)),
            "wheel": b64(struct.pack(">Bi", 3, 120)),
            "key": b64(struct.pack(">BHB", 4, 0x41, 1)),
            "text": b64(b"\x05" + "Olá 😀".encode("utf-8")),
            "screen": b64(struct.pack(">IIII", 1920, 1080, 1920, 1080)),
            "tiles": b64(tiles),
            "monitors": b64(json.dumps({"count": 3, "current": 1, "sizes": [[1920, 1080], [1920, 1080], [1280, 1024]]}).encode()),
        }
    )
)

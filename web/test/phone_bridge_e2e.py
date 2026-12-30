"""End-to-end test of the phone bridge (src/sessiondesk/phone_bridge.py) without Tailscale:
serves the phone app, refuses paths outside it, and pipes the TS phone client into the real
Python HostAuth. Run from the repo root:  python web/test/phone_bridge_e2e.py
(needs `npm run build` done, for web/dist)."""
import os
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from sessiondesk.phone_bridge import PhoneBridge, static_response  # noqa: E402
from sessiondesk.protocol import MsgType, pack_message  # noqa: E402
from sessiondesk.secure_channel import HostAuth  # noqa: E402

PW = "senha-do-pc#99"
auth = HostAuth(PW, os.urandom(16))


def fake_host(sock, label, origin):
    def run():
        sock.settimeout(10)
        chan, _info = auth.handshake(sock)
        if chan is None:
            sock.sendall(pack_message(MsgType.AUTH_FAIL, b"{}"))  # what HostServer._login does
            sock.close()
            return
        t, _ = chan.recv()
        assert t == MsgType.IDENTIFY, t  # the viewer says who it is first, like with the real host
        t, _ = chan.recv()
        assert t == MsgType.PING, t
        chan.send(MsgType.PONG)

    threading.Thread(target=run, daemon=True).start()


dist = ROOT / "web" / "dist"
code, ctype, body = static_response(dist, "/")
assert code == 200 and b'id="root"' in body and ctype.startswith("text/html"), "phone page"
assert static_response(dist, "/../../src/sessiondesk/config_store.py")[0] == 404, "path traversal"
assert static_response(dist, "/manifest.webmanifest")[0] == 200
print("  ok static files, manifest, traversal refused")

bridge = PhoneBridge(dist, 0, fake_host)
bridge._publish = lambda: None  # no Tailscale in the test
bridge.start()
assert bridge.port, bridge.status
page = urllib.request.urlopen(f"http://127.0.0.1:{bridge.port}/").read()
assert b'id="root"' in page
print("  ok HTTP GET / through the bridge")

node = ["node", "--experimental-strip-types", "--no-warnings", str(ROOT / "web" / "test" / "direct.test.ts")]
url = f"ws://127.0.0.1:{bridge.port}/direct"
for pw, expect in ((PW, "ok"), ("errada", "fail")):
    r = subprocess.run([*node, url, pw, expect], capture_output=True, text=True, timeout=60)
    print(r.stdout.rstrip())
    assert r.returncode == 0, r.stderr
bridge.stop()
print("phone bridge e2e: all ok")

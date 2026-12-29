"""Integration test for the WebSocket bridge: a phone-like WS client logs in and views a
host through the bridge, and bytes flow both ways. Run:  python relay/test_ws_bridge.py
"""
import asyncio
import json
import os
import ssl
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import relay_server as rs
from ws_bridge import start_ws_bridge
from websockets.asyncio.client import connect

HOST_ID = "123456789"
HOST_KEY = "k" * 20
PW = "senha123"


async def fake_host(port: int, cctx: ssl.SSLContext, token: str, ready: asyncio.Event, data_box: dict) -> None:
    r, w = await asyncio.open_connection("127.0.0.1", port, ssl=cctx)
    w.write((json.dumps({"role": "host", "id": HOST_ID, "key": HOST_KEY, "token": token}) + "\n").encode())
    await w.drain()
    assert json.loads(await r.readline())["ok"], "host registration failed"
    ready.set()
    # wait for the relay to tell us a viewer wants in
    line = await r.readline()
    msg = json.loads(line)
    assert msg.get("cmd") == "open", f"expected open, got {msg}"
    dr, dw = await asyncio.open_connection("127.0.0.1", port, ssl=cctx)
    dw.write((json.dumps({"role": "data", "session": msg["session"]}) + "\n").encode())
    await dw.drain()
    # echo test: read the phone's bytes, answer
    got = await dr.readexactly(len(b"PING-FROM-PHONE"))
    data_box["got"] = got
    dw.write(b"PONG-FROM-HOST")
    await dw.drain()
    await asyncio.sleep(0.5)


async def main() -> int:
    tmp = tempfile.mkdtemp(prefix="sd-relay-test-")
    relay = rs.Relay(tmp, 50, os.path.join(tmp, "updates"))
    relay.acc.create("tester", "Tester", PW, admin=True)
    relay.acc.users["tester"]["must_change"] = False
    relay.acc.save()

    cert, key, _fp = rs.ensure_certificate(tmp)
    sctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    sctx.load_cert_chain(cert, key)
    cctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    cctx.check_hostname = False
    cctx.verify_mode = ssl.CERT_NONE

    async def on_conn(reader, writer):
        await relay.handle(reader, writer)

    tcp = await asyncio.start_server(on_conn, "127.0.0.1", 0, ssl=sctx)
    tcp_port = tcp.sockets[0].getsockname()[1]
    ws_server = await start_ws_bridge(relay, "127.0.0.1", 0)
    ws_port = ws_server.sockets[0].getsockname()[1]

    # token for the fake host (TLS)
    host_token = relay.acc.new_token("tester")
    ready = asyncio.Event()
    data_box: dict = {}
    host_task = asyncio.create_task(fake_host(tcp_port, cctx, host_token, ready, data_box))
    await asyncio.wait_for(ready.wait(), timeout=5)

    # 1) login over its own WebSocket (one role per connection, like the desktop)
    async with connect(f"ws://127.0.0.1:{ws_port}") as ws:
        await ws.send(json.dumps({"role": "login", "user": "tester", "password": PW}) + "\n")
        reply = json.loads(await ws.recv())
        assert reply.get("ok") and reply.get("token"), f"login failed: {reply}"
        view_token = reply["token"]
    print("  ok login through the WebSocket bridge")

    # 2) view over a second WebSocket, then the byte pipe to the host
    async with connect(f"ws://127.0.0.1:{ws_port}") as ws:
        await ws.send(json.dumps({"role": "view", "id": HOST_ID, "token": view_token}) + "\n")
        ok = json.loads(await ws.recv())
        assert ok.get("ok"), f"view failed: {ok}"
        print("  ok view accepted; relay connected us to the host")
        await ws.send(b"PING-FROM-PHONE")
        back = await ws.recv()
        assert back == b"PONG-FROM-HOST", f"got {back!r}"
        print("  ok bytes flow phone -> host and host -> phone through the bridge")

    await asyncio.wait_for(host_task, timeout=5)
    assert data_box.get("got") == b"PING-FROM-PHONE", f"host received {data_box.get('got')!r}"
    print("  ok host received the phone's bytes intact")

    ws_server.close()
    tcp.close()
    print("\nALL PASS — the WebSocket bridge carries the relay protocol end to end.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

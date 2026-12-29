"""WebSocket front door for the relay, so a phone (SessionDesk PWA/APK in a WebView) can
speak the exact same protocol a desktop speaks over TLS — login / view, then a byte pipe
to the host. The relay logic is reused UNCHANGED: a WebSocket is adapted to an asyncio
reader/writer pair and handed to Relay.handle.

The bridge listens in plaintext on 127.0.0.1; put a TLS front with a browser-trusted
certificate before it. With Tailscale that is one command on the relay machine (tailnet-only,
free cert), so nothing is exposed to the public internet:

    tailscale serve --bg --https=443 http://127.0.0.1:21117

The phone (with Tailscale) then connects to  wss://<machine>.<tailnet>.ts.net/
End-to-end encryption is unchanged: the bridge only forwards sealed bytes.
"""
import asyncio
import logging

log = logging.getLogger("relay.ws")


class _WsWriter:
    """Looks like an asyncio StreamWriter to Relay.handle, but sends over a WebSocket."""

    def __init__(self, ws):
        self._ws = ws
        self._buf = bytearray()
        self._closing = False

    def write(self, data: bytes) -> None:
        self._buf += data

    async def drain(self) -> None:
        if self._buf:
            data = bytes(self._buf)
            self._buf.clear()
            await self._ws.send(data)

    def close(self) -> None:
        # Mark only; the handler closes the WebSocket once (after Relay.handle returns and
        # every buffered reply has been drained), so a one-shot reply is never cut off.
        self._closing = True

    def is_closing(self) -> bool:
        return self._closing

    def get_extra_info(self, name: str, default=None):
        if name == "peername":
            return self._ws.remote_address
        return default  # "socket" -> None, so the relay skips TCP-only keepalive tuning


async def _feed(ws, reader: asyncio.StreamReader) -> None:
    try:
        async for msg in ws:
            reader.feed_data(msg.encode("utf-8") if isinstance(msg, str) else msg)
    except Exception:
        pass
    finally:
        reader.feed_eof()


async def start_ws_bridge(relay, host: str, port: int):
    """Starts the WebSocket server; returns the server object (caller keeps it alive)."""
    from websockets.asyncio.server import serve

    async def handler(ws):
        reader = asyncio.StreamReader()
        writer = _WsWriter(ws)
        feeder = asyncio.create_task(_feed(ws, reader))
        try:
            await relay.handle(reader, writer)
        except Exception:
            log.exception("ws handler error")
        finally:
            feeder.cancel()
            try:
                await ws.close()
            except Exception:
                pass

    server = await serve(handler, host, port, max_size=None)
    log.info("WebSocket bridge on %s:%d (put a TLS front like `tailscale serve` before it)", host, port)
    return server

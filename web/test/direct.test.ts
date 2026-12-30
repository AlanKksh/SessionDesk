// Phone client straight to a PC's phone bridge (no relay), against the REAL Python host auth.
// Driven by web/test/phone_bridge_e2e.py, which starts the bridge and passes its URL.
// Run:  node --experimental-strip-types web/test/direct.test.ts <ws-url> <password> <expect: ok|fail>
import assert from "node:assert/strict";
import { Msg } from "../src/net/viewer.ts";
import { StreamTransport } from "../src/net/transport.ts";
import { connectDirect } from "../src/net/relay.ts";

const [url, password, expect] = process.argv.slice(2);

const ws = new WebSocket(url);
ws.binaryType = "arraybuffer";
await new Promise((ok, fail) => {
  ws.onopen = ok;
  ws.onerror = () => fail(new Error("websocket did not open"));
});
const t = new StreamTransport((d) => ws.send(d));
ws.onmessage = (e) => t.feed(new Uint8Array(e.data as ArrayBuffer));

try {
  const chan = await connectDirect(t, { accessPassword: password, clientName: "Celular", clientId: "teste", appVersion: "9.9.9" });
  assert.equal(expect, "ok", "handshake should have failed with the wrong password");
  await chan.send(Msg.PING);
  const [type] = await chan.recv();
  assert.equal(type, Msg.PONG);
  console.log("  ok direct handshake + PING/PONG through the bridge");
} catch (e) {
  if (expect !== "fail") throw e;
  console.log("  ok wrong password refused:", (e as Error).message);
} finally {
  ws.close();
}

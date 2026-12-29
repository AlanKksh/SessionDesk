// Drives the browser viewer (relay protocol + handshake + sealed channel) end-to-end against
// a fake relay+host wired in memory, both sides using the real TS crypto.
// Run:  node --experimental-strip-types web/test/relay.test.ts
import assert from "node:assert/strict";
import {
  FrameReader,
  MsgType,
  SecureChannel,
  derive,
  fromB64,
  packMessage,
  passwordKey,
  proof,
  toB64,
} from "../src/net/securechannel.ts";
import { StreamTransport } from "../src/net/transport.ts";
import { connectViewer } from "../src/net/relay.ts";

const enc = new TextEncoder();
const dec = new TextDecoder();
const ACCESS_PW = "senha-do-pc#99";

// two StreamTransports wired back to back (stand-in for the WebSocket both ways)
let server: StreamTransport;
const client = new StreamTransport((b) => server.feed(b));
server = new StreamTransport((b) => client.feed(b));

function eq(a: Uint8Array, b: Uint8Array): boolean {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
  return true;
}

async function runHost(): Promise<Record<string, unknown>> {
  // relay phase
  const view = JSON.parse(await server.readLine());
  assert.equal(view.role, "view", "relay got a view request");
  assert.equal(view.id, "host-1", "view targets the right id");
  assert.equal(view.token, "TESTTOKEN", "view carries the login token");
  server.sendLine({ ok: true });
  server.beginFrames();

  // secure handshake (host side)
  const [t1, p1] = await server.frames.recv();
  assert.equal(t1, MsgType.HELLO, "host received HELLO");
  const nv = fromB64(JSON.parse(dec.decode(p1)).nv);
  const salt = Uint8Array.from({ length: 16 }, (_, i) => i + 5);
  const nh = crypto.getRandomValues(new Uint8Array(32));
  const { auth, kV2H, kH2V } = await derive(passwordKey(ACCESS_PW, salt), nv, nh);
  server.send(packMessage(MsgType.CHALLENGE, enc.encode(JSON.stringify({ v: 2, app: "host", salt: toB64(salt), nh: toB64(nh) }))));

  const [t2, p2] = await server.frames.recv();
  assert.equal(t2, MsgType.PROOF, "host received PROOF");
  assert.ok(eq(p2, await proof(auth, enc.encode("viewer"), nv, nh)), "viewer proof is correct");
  server.send(packMessage(MsgType.AUTH_OK, await proof(auth, enc.encode("host"), nv, nh)));

  // sealed channel: host sends with kH2V, receives with kV2H
  const hostChan = await SecureChannel.create(server, kH2V, kV2H);
  const [it, ip] = await hostChan.recv();
  assert.equal(it, MsgType.IDENTIFY, "host received sealed IDENTIFY");
  const ident = JSON.parse(dec.decode(ip));
  // push one screen update so the client can prove it decodes host frames
  await hostChan.send(8, enc.encode("SCREEN-INFO"));
  return ident;
}

async function runViewer(): Promise<void> {
  const channel = await connectViewer(client, {
    peerId: "host-1",
    token: "TESTTOKEN",
    accessPassword: ACCESS_PW,
    clientName: "Celular",
    clientId: "phone-1",
  });
  const [t, p] = await channel.recv();
  assert.equal(t, 8, "viewer got SCREEN_INFO type");
  assert.equal(dec.decode(p), "SCREEN-INFO", "viewer decoded the host screen message");
}

const [ident] = await Promise.all([runHost(), runViewer()]);
assert.equal(ident.id, "phone-1", "host sees the viewer id");
assert.equal(ident.name, "Celular", "host sees the viewer name");
console.log("  ok relay view accepted");
console.log("  ok secure handshake through the relay");
console.log("  ok sealed IDENTIFY + screen message both directions");
console.log("  ok line/frame handoff on one stream");

// --- unit: StreamTransport must not mistake frame bytes that contain 0x0A for a line
{
  let sink: Uint8Array[] = [];
  const t = new StreamTransport((b) => sink.push(b));
  const linePromise = t.readLine();
  t.feed(enc.encode('{"ok":true}\n'));
  const line = await linePromise;
  assert.equal(JSON.parse(line).ok, true, "read the ok line");
  t.beginFrames();
  // a frame whose payload contains a newline byte (0x0A) must survive intact
  const payload = new Uint8Array([1, 10, 2, 10, 3]);
  t.feed(packMessage(99, payload));
  const [type, got] = await t.frames.recv();
  assert.equal(type, 99, "frame type after handoff");
  assert.ok(eq(got, payload), "newline bytes in a frame are not split as a line");
  console.log("  ok binary frames with 0x0A survive the line/frame switch");
}

console.log("\nALL PASS — browser viewer talks the relay + secure channel end-to-end.");

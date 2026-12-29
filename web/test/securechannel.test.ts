// Proves the browser SecureChannel is wire-compatible with the Python host.
// Run:  node --experimental-strip-types web/test/securechannel.test.ts <vectors.json>
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  FrameReader,
  MsgType,
  SecureChannel,
  clientHandshake,
  derive,
  fromB64,
  packMessage,
  passwordKey,
  proof,
  toB64,
  type RawTransport,
} from "../src/net/securechannel.ts";

const v = JSON.parse(readFileSync(process.argv[2], "utf-8"));
const enc = new TextEncoder();
const dec = new TextDecoder();
const b = (s: string) => fromB64(s);

function eqB64(actual: Uint8Array, expectedB64: string, label: string) {
  assert.equal(toB64(actual), expectedB64, label);
  console.log("  ok", label);
}

// 1. key derivation matches the host exactly
eqB64(passwordKey(v.password, b(v.salt)), v.pk, "scrypt password_key");
const { auth, kV2H, kH2V } = await derive(b(v.pk), b(v.nv), b(v.nh));
eqB64(auth, v.auth, "HKDF auth key");
eqB64(kV2H, v.kV2H, "HKDF viewer->host key");
eqB64(kH2V, v.kH2V, "HKDF host->viewer key");
eqB64(await proof(auth, enc.encode("viewer"), b(v.nv), b(v.nh)), v.proofViewer, "HMAC proof viewer");
eqB64(await proof(auth, enc.encode("host"), b(v.nv), b(v.nh)), v.proofHost, "HMAC proof host");

// 2. sealing is byte-identical to the host (same AES-GCM keys, counter nonces)
const out: Uint8Array[] = [];
const frames = new FrameReader();
const transport: RawTransport = { send: (d) => out.push(d), frames };
const chan = await SecureChannel.create(transport, b(v.kV2H), b(v.kH2V));

await chan.send(14, enc.encode('{"hello":"world"}'));
await chan.send(7, enc.encode("second message"));
eqB64(out[0].slice(5), v.sealed0, "AES-GCM seal #0 (counter 0)");
eqB64(out[1].slice(5), v.sealed1, "AES-GCM seal #1 (counter 1)");

// 3. we can open a message the host sealed for us
frames.feed(packMessage(MsgType.SEALED, b(v.host0)));
const [type, payload] = await chan.recv();
assert.equal(type, 8, "host message type");
assert.equal(dec.decode(payload), "screen-info-from-host", "host message payload");
console.log("  ok decrypt host->viewer message");

// 4. full handshake against an interactive fake host that uses the SAME crypto
const salt = b(v.salt);
const nh = b(v.nh);
const out2: Uint8Array[] = [];
const frames2 = new FrameReader();
let hostAuth: Uint8Array;
let clientNv: Uint8Array;
const fakeHost: RawTransport = {
  frames: frames2,
  send: (d) => {
    out2.push(d);
    const t = d[0];
    const pay = d.slice(5);
    void (async () => {
      if (t === MsgType.HELLO) {
        clientNv = fromB64(JSON.parse(dec.decode(pay)).nv);
        const der = await derive(passwordKey(v.password, salt), clientNv, nh);
        hostAuth = der.auth;
        const challenge = { v: 2, app: "host", salt: v.salt, nh: v.nh };
        frames2.feed(packMessage(MsgType.CHALLENGE, enc.encode(JSON.stringify(challenge))));
      } else if (t === MsgType.PROOF) {
        const expect = await proof(hostAuth, enc.encode("viewer"), clientNv, nh);
        assert.equal(toB64(pay), toB64(expect), "host verifies the viewer's proof");
        frames2.feed(packMessage(MsgType.AUTH_OK, await proof(hostAuth, enc.encode("host"), clientNv, nh)));
      }
    })();
  },
};
const chan2 = await clientHandshake(fakeHost, v.password, "Celular", "phone-1");
assert.ok(chan2 instanceof SecureChannel, "handshake returned a SecureChannel");
assert.equal(out2[0][0], MsgType.HELLO, "sent HELLO first");
assert.equal(out2[1][0], MsgType.PROOF, "sent PROOF after challenge");
assert.equal(out2[2][0], MsgType.SEALED, "IDENTIFY is sealed");
console.log("  ok full client handshake (interactive loopback)");

// wrong password must be rejected
let rejected = false;
try {
  const out3: Uint8Array[] = [];
  const frames3 = new FrameReader();
  const badHost: RawTransport = {
    frames: frames3,
    send: (d) => {
      out3.push(d);
      void (async () => {
        if (d[0] === MsgType.HELLO) {
          const nv = fromB64(JSON.parse(dec.decode(d.slice(5))).nv);
          const der = await derive(passwordKey("OUTRA-senha", salt), nv, nh);
          frames3.feed(packMessage(MsgType.CHALLENGE, enc.encode(JSON.stringify({ v: 2, salt: v.salt, nh: v.nh }))));
          // host signs AUTH_OK with a key from a different password -> client must refuse
          frames3.feed(packMessage(MsgType.AUTH_OK, await proof(der.auth, enc.encode("host"), nv, nh)));
        }
      })();
    },
  };
  await clientHandshake(badHost, v.password, "Celular", "phone-1");
} catch {
  rejected = true;
}
assert.ok(rejected, "impostor host (wrong password) is rejected");
console.log("  ok impostor host rejected");

console.log("\nALL PASS — browser channel is wire-compatible with the Python host.");

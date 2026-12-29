// Browser port of src/sessiondesk/secure_channel.py — the SAME password-authenticated,
// AES-256-GCM sealed channel the desktop client speaks, so a phone can connect directly
// to a host (end-to-end: not even the relay can read it). Wire-compatible with the Python
// host; verified against it by test/securechannel_vectors.py.
import { scrypt } from "@noble/hashes/scrypt";

export const MsgType = {
  AUTH_OK: 2,
  AUTH_FAIL: 3,
  HELLO: 9,
  CHALLENGE: 10,
  PROOF: 11,
  SEALED: 12,
  IDENTIFY: 14,
} as const;

const PROTOCOL_VERSION = 2;
const SCRYPT = { N: 2 ** 15, r: 8, p: 1, dkLen: 32 };

const enc = new TextEncoder();
const dec = new TextDecoder();

export function concat(...parts: Uint8Array[]): Uint8Array {
  const total = parts.reduce((n, p) => n + p.length, 0);
  const out = new Uint8Array(total);
  let o = 0;
  for (const p of parts) {
    out.set(p, o);
    o += p.length;
  }
  return out;
}

export function toB64(b: Uint8Array): string {
  let s = "";
  for (const byte of b) s += String.fromCharCode(byte);
  return btoa(s);
}

export function fromB64(s: string): Uint8Array {
  const bin = atob(s);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

// scrypt(password, salt): slow on purpose, so a stolen handshake can't be brute-forced.
export function passwordKey(password: string, salt: Uint8Array): Uint8Array {
  return scrypt(enc.encode(password), salt, { N: SCRYPT.N, r: SCRYPT.r, p: SCRYPT.p, dkLen: SCRYPT.dkLen });
}

// HKDF -> auth key + one AES key per direction (viewer->host, host->viewer).
export async function derive(
  pk: Uint8Array,
  nv: Uint8Array,
  nh: Uint8Array
): Promise<{ auth: Uint8Array; kV2H: Uint8Array; kH2V: Uint8Array }> {
  const key = await crypto.subtle.importKey("raw", pk, "HKDF", false, ["deriveBits"]);
  const bits = await crypto.subtle.deriveBits(
    { name: "HKDF", hash: "SHA-256", salt: concat(nv, nh), info: enc.encode("sessiondesk v2") },
    key,
    96 * 8
  );
  const okm = new Uint8Array(bits);
  return { auth: okm.slice(0, 32), kV2H: okm.slice(32, 64), kH2V: okm.slice(64, 96) };
}

export async function proof(authKey: Uint8Array, who: Uint8Array, nv: Uint8Array, nh: Uint8Array): Promise<Uint8Array> {
  const key = await crypto.subtle.importKey("raw", authKey, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const sig = await crypto.subtle.sign("HMAC", key, concat(who, nv, nh));
  return new Uint8Array(sig);
}

function equal(a: Uint8Array, b: Uint8Array): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a[i] ^ b[i];
  return diff === 0;
}

// pack_message: [1 byte type][4 byte big-endian length][payload]
export function packMessage(type: number, payload: Uint8Array = new Uint8Array(0)): Uint8Array {
  const head = new Uint8Array(5);
  head[0] = type;
  new DataView(head.buffer).setUint32(1, payload.length, false);
  return concat(head, payload);
}

/** Reassembles pack_message frames from a byte stream that arrives in arbitrary chunks. */
export class FrameReader {
  private buf = new Uint8Array(0);
  private waiters: Array<(m: [number, Uint8Array]) => void> = [];
  private queue: Array<[number, Uint8Array]> = [];

  feed(chunk: Uint8Array): void {
    this.buf = concat(this.buf, chunk);
    for (;;) {
      if (this.buf.length < 5) break;
      const len = new DataView(this.buf.buffer, this.buf.byteOffset, 5).getUint32(1, false);
      if (this.buf.length < 5 + len) break;
      const type = this.buf[0];
      const payload = this.buf.slice(5, 5 + len);
      this.buf = this.buf.slice(5 + len);
      const w = this.waiters.shift();
      if (w) w([type, payload]);
      else this.queue.push([type, payload]);
    }
  }

  recv(): Promise<[number, Uint8Array]> {
    const ready = this.queue.shift();
    if (ready) return Promise.resolve(ready);
    return new Promise((resolve) => this.waiters.push(resolve));
  }
}

/** Something that carries raw bytes to the host (native TLS socket in the APK, or a WebSocket). */
export interface RawTransport {
  send(data: Uint8Array): void; // write raw bytes
  frames: FrameReader; // incoming bytes, already reassembled into messages
}

/** AES-256-GCM sealed messages with counter nonces (4 zero bytes + 8-byte big-endian counter). */
export class SecureChannel {
  private txCtr = 0;
  private rxCtr = 0;
  private transport: RawTransport;
  private txKey: CryptoKey;
  private rxKey: CryptoKey;
  private constructor(transport: RawTransport, txKey: CryptoKey, rxKey: CryptoKey) {
    this.transport = transport;
    this.txKey = txKey;
    this.rxKey = rxKey;
  }

  static async create(transport: RawTransport, sendKey: Uint8Array, recvKey: Uint8Array): Promise<SecureChannel> {
    const tx = await crypto.subtle.importKey("raw", sendKey, "AES-GCM", false, ["encrypt"]);
    const rx = await crypto.subtle.importKey("raw", recvKey, "AES-GCM", false, ["decrypt"]);
    return new SecureChannel(transport, tx, rx);
  }

  private static nonce(ctr: number): Uint8Array {
    const n = new Uint8Array(12);
    // counter in the low 8 bytes, big-endian; fits well within 2^53 messages per session
    new DataView(n.buffer).setBigUint64(4, BigInt(ctr), false);
    return n;
  }

  async send(type: number, payload: Uint8Array = new Uint8Array(0)): Promise<void> {
    const plain = concat(new Uint8Array([type]), payload);
    const sealed = new Uint8Array(
      await crypto.subtle.encrypt({ name: "AES-GCM", iv: SecureChannel.nonce(this.txCtr), tagLength: 128 }, this.txKey, plain)
    );
    this.txCtr++;
    this.transport.send(packMessage(MsgType.SEALED, sealed));
  }

  async recv(): Promise<[number, Uint8Array]> {
    const [outer, data] = await this.transport.frames.recv();
    if (outer !== MsgType.SEALED) throw new Error("unencrypted message rejected");
    let plainBuf: ArrayBuffer;
    try {
      plainBuf = await crypto.subtle.decrypt(
        { name: "AES-GCM", iv: SecureChannel.nonce(this.rxCtr), tagLength: 128 },
        this.rxKey,
        data
      );
    } catch {
      throw new Error("integrity check failed");
    }
    this.rxCtr++;
    const plain = new Uint8Array(plainBuf);
    return [plain[0], plain.slice(1)];
  }
}

export class AuthError extends Error {
  code: string;
  retryAfter: number;
  constructor(message: string, code = "", retryAfter = 0) {
    super(message);
    this.code = code;
    this.retryAfter = retryAfter;
  }
}

function raiseFail(payload: Uint8Array): never {
  let info: Record<string, unknown> = {};
  try {
    info = JSON.parse(dec.decode(payload));
  } catch {
    /* empty */
  }
  if (info.reason === "locked") throw new AuthError(`Muitas senhas erradas. Bloqueado por ${info.retry ?? 60}s.`, "locked", Number(info.retry) || 60);
  if (info.reason === "version") throw new AuthError("Seu SessionDesk está desatualizado.", "update_self");
  throw new AuthError("Senha incorreta.");
}

/** viewer side of the handshake (mirrors client_handshake in secure_channel.py). */
export async function clientHandshake(
  transport: RawTransport,
  password: string,
  clientName: string,
  clientId: string,
  visitorToken = "",
  profile: Record<string, unknown> = {},
  appVersion = ""
): Promise<SecureChannel> {
  const nv = crypto.getRandomValues(new Uint8Array(32));
  const hello = { v: PROTOCOL_VERSION, app: appVersion, n: clientName, id: clientId, nv: toB64(nv) };
  transport.send(packMessage(MsgType.HELLO, enc.encode(JSON.stringify(hello))));

  let [t, payload] = await transport.frames.recv();
  if (t === MsgType.AUTH_FAIL) raiseFail(payload);
  if (t !== MsgType.CHALLENGE) throw new AuthError("O PC remoto usa uma versão antiga do SessionDesk.", "update_remote");
  const ch = JSON.parse(dec.decode(payload));
  const salt = fromB64(ch.salt);
  const nh = fromB64(ch.nh);
  if (nh.length !== 32 || salt.length < 16 || salt.length > 64) throw new AuthError("Resposta inválida do PC remoto.");

  const { auth, kV2H, kH2V } = await derive(passwordKey(password, salt), nv, nh);
  transport.send(packMessage(MsgType.PROOF, await proof(auth, enc.encode("viewer"), nv, nh)));

  [t, payload] = await transport.frames.recv();
  if (t === MsgType.AUTH_FAIL) raiseFail(payload);
  const expect = await proof(auth, enc.encode("host"), nv, nh);
  if (t !== MsgType.AUTH_OK || !equal(payload, expect)) throw new AuthError("O PC remoto não comprovou a senha (possível impostor).");

  const chan = await SecureChannel.create(transport, kV2H, kH2V);
  const ident = { id: clientId, name: clientName, token: visitorToken, ...profile };
  await chan.send(MsgType.IDENTIFY, enc.encode(JSON.stringify(ident)));
  return chan;
}
